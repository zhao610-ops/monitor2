"""问卷纯程序校验：结构、覆盖、语义待确认三项分离，无模型调用。

来源存在不等于语义得到证明。全局通过仅代表当前可检查约束通过，
不是实际市场数据真实性或模型结论的背书。
"""
from __future__ import annotations

from collections import Counter, deque
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.utils.document_model import DocumentBundle, SourceEntry, validate_location
from app.utils.questionnaire_v2 import QuestionnaireV2, validate_questionnaire_v2

VALIDATOR_VERSION = "0.3.2"


class ValidationIssue(BaseModel):
    code: str
    severity: Literal["error", "warning", "info"] = "error"
    source_refs: list[str] = Field(default_factory=list)
    message: str
    path: str = ""
    qid: str | None = None


class ValidationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["pass", "confirm", "block"] = "pass"
    scope: Literal["global", "section"] = "global"
    structural: list[ValidationIssue] = Field(default_factory=list)
    coverage: list[ValidationIssue] = Field(default_factory=list)
    semantic: list[ValidationIssue] = Field(default_factory=list)
    retry_targets: list[dict] = Field(default_factory=list)
    needs_confirmation: list[dict] = Field(default_factory=list)

    def add(self, group, code, message, *, severity="error", refs=None, path="", qid=None):
        getattr(self, group).append(ValidationIssue(code=code, message=message, severity=severity, source_refs=refs or [], path=path, qid=qid))

    def finish(self):
        all_issues = self.structural + self.coverage + self.semantic
        self.status = "block" if any(i.severity == "error" for i in all_issues) else "confirm" if any(i.severity == "warning" for i in all_issues) else "pass"
        self.retry_targets = [{"qid": qid, "reason": "题目结构或来源需重新核对"} for qid in sorted({i.qid for i in all_issues if i.qid and i.severity == "error"})]
        self.needs_confirmation = [{"kind": i.code, "source_refs": i.source_refs, "message": i.message} for i in all_issues if i.severity == "warning"]
        return self


def _walk(value, path=""):
    if isinstance(value, dict):
        yield value, path
        for key, item in value.items():
            yield from _walk(item, f"{path}/{key}")
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from _walk(item, f"{path}/{i}")


class QuestionnaireValidator:
    def validate_quota_section(self, quota) -> ValidationReport:
        """提前检查配额单位和条件语法，跨题引用留给全局校验。"""
        report = ValidationReport(scope="section")
        data = quota.model_dump(by_alias=True, mode="json")
        self._quota(data, {}, {}, report, scope="section")
        return report.finish()

    def validate_section(self, questions: list, registry: dict) -> ValidationReport:
        """逐章只查本地结构与来源；不把尚未解析的跨章引用当错误。"""
        return self.validate({"meta": {"schema_version": "2.0"}, "sections": [], "questions": questions, "parse_quality": {}}, None, registry, scope="section")

    def validate(self, questionnaire, document_index, registry, *, scope="global") -> ValidationReport:
        report = ValidationReport(scope=scope)
        data = questionnaire.model_dump(by_alias=True, mode="json") if isinstance(questionnaire, QuestionnaireV2) else questionnaire
        try:
            schema_issues = validate_questionnaire_v2(data)
            for issue in schema_issues:
                report.add("structural", "SCHEMA_INVALID", issue["message"], path=issue["path"])
            if schema_issues:
                return report.finish()
            model = QuestionnaireV2.model_validate(data)
            data = model.model_dump(by_alias=True, mode="json")
        except (ValidationError, TypeError, ValueError) as exc:
            report.add("structural", "MODEL_INVALID", str(exc))
            return report.finish()

        sources = {}
        if not isinstance(registry, dict):
            report.add("structural", "REGISTRY_INVALID", "来源注册表必须是对象")
            return report.finish()
        for sid, raw in registry.items():
            try:
                entry = raw if isinstance(raw, SourceEntry) else SourceEntry.model_validate(raw)
                if sid != entry.source_id:
                    raise ValueError("注册表键与来源编号不一致")
                sources[sid] = entry
                for error in validate_location(entry.kind, entry.location):
                    report.add("structural", "INVALID_LOCATION", error, refs=[sid])
            except (ValueError, TypeError) as exc:
                report.add("structural", "REGISTRY_INVALID", str(exc))

        questions = data["questions"]
        if not questions or not any(q["type"] != "instruction" for q in questions):
            report.add("structural", "EMPTY_QUESTIONNAIRE", "问卷至少需要一道非说明题")
        for key, items in (("qid", questions), ("id", data["sections"])):
            for value, count in Counter(item[key] for item in items).items():
                if count > 1:
                    report.add("structural", "DUPLICATE_ID", f"重复 {key}: {value}")
        by_qid = {q["qid"]: q for q in questions}
        sections = {s["id"] for s in data["sections"]}
        aliases = {}
        for q in questions:
            if q["quota_key"]:
                aliases.setdefault(q["quota_key"], []).append(q)

        used_refs = set()
        for obj, path in _walk(data):
            refs = obj.get("source_refs", [])
            if not isinstance(refs, list) or not all(isinstance(sid, str) for sid in refs):
                report.add("structural", "SOURCE_REFS_INVALID", "来源引用必须是字符串列表", path=path)
                continue
            if "source_id" in obj:
                if not isinstance(obj["source_id"], str):
                    report.add("structural", "SOURCE_REFS_INVALID", "来源编号必须是字符串", path=path)
                    continue
                refs = refs + [obj["source_id"]]
            for sid in refs:
                if sid not in sources:
                    report.add("structural", "SOURCE_MISSING", f"来源不存在: {sid}", path=path)
                elif not path.startswith("/parse_quality"):
                    used_refs.add(sid)

        for q in questions:
            qid = q["qid"]
            if scope == "global" and q["section_id"] not in sections:
                report.add("structural", "SECTION_MISSING", "题目所属章节不存在", qid=qid)
            if not q["source_refs"]:
                report.add("structural", "QUESTION_SOURCE_MISSING", "题目缺少来源", qid=qid)
            if q["type"] == "unresolved" or q["unresolved"] is not None:
                report.add("structural", "UNRESOLVED_QUESTION", "题目或规则尚未解析完成", qid=qid)
            if not q["text"].strip() and q["type"] != "unresolved":
                report.add("structural", "EMPTY_QUESTION_TEXT", "题干为空", qid=qid)
            if q["outline"] and q["outline"]["conflict"]:
                report.add("semantic", "SOURCE_CONFLICT", "大纲与详表存在待确认差异", severity="warning", refs=q["outline"]["source_refs"], qid=qid)
            groups = [q["options"]] + [s["options"] for s in q["sub_questions"]]
            for group in groups:
                for field in ("option_id", "code"):
                    values = [o[field] for o in group if o[field] is not None]
                    if len(values) != len(set(values)) or (field == "option_id" and any(not v for v in values)):
                        report.add("structural", "OPTION_ID_INVALID", "选项编号为空或重复", qid=qid)
                for option in group:
                    if not option["text"].strip() or not option["source_refs"]:
                        report.add("structural", "OPTION_INCOMPLETE", "选项缺少文字或来源", qid=qid)
            for sub in q["sub_questions"]:
                if not sub["options"] or not sub["source_refs"]:
                    report.add("structural", "SUBQUESTION_INCOMPLETE", "矩阵子题缺少选项或来源", qid=qid)
            for items in (q["sub_questions"], q["rows"]):
                codes = [item["code"] for item in items]
                if len(codes) != len(set(codes)) or any(not code for code in codes):
                    report.add("structural", "MATRIX_CODE_INVALID", "矩阵行或子题编号为空或重复", qid=qid)
            for row in q["rows"]:
                if not row["text"] or not row["source_refs"]:
                    report.add("structural", "MATRIX_ROW_INCOMPLETE", "矩阵行缺少文字或来源", qid=qid)
            if q["scale"] and q["scale"]["min"] >= q["scale"]["max"]:
                report.add("structural", "SCALE_RANGE_INVALID", "量表下限必须小于上限", qid=qid)
            if q["max_selections"] and q["max_selections"] > len(q["options"]):
                report.add("structural", "SELECTION_LIMIT_INVALID", "最多选择数超过选项数", qid=qid)
            for rule in q["routing_rules"]:
                when = rule["when"]
                if rule["action"] != "terminate" or not isinstance(when.get("operator"), str) or when.get("operator") not in {"selected", "not_selected", "none_selected", "all_selected", "equals", "not_equals"}:
                    report.add("structural", "UNSUPPORTED_ROUTING", "存在尚不支持的执行规则，不能默认忽略", qid=qid)
                if not all(isinstance(when.get(key, []), list) and all(isinstance(v, str) for v in when.get(key, [])) for key in ("option_codes", "option_ids")):
                    report.add("structural", "ROUTING_INVALID", "选项引用必须是字符串列表", qid=qid)
                    continue
                codes = {o["code"] for o in q["options"] if o["code"] is not None}
                ids = {o["option_id"] for o in q["options"]}
                if not (when.get("option_codes") or when.get("option_ids")) or any(c not in codes for c in when.get("option_codes", [])) or any(i not in ids for i in when.get("option_ids", [])):
                    report.add("structural", "ROUTING_OPTION_MISSING", "终止规则引用了不存在的选项或缺少选项", qid=qid)
            if scope == "section":
                self._condition_syntax(q["respondent_condition"]["parsed"], report, qid=qid)
            if scope == "global":
                self._raw_condition(q["respondent_condition"], report, qid=qid)
                self._condition(q["respondent_condition"]["parsed"], by_qid, report, qid=qid)
                if q["pipe"]:
                    if q["pipe"]["mode"] != "for_each_selected":
                        report.add("structural", "PIPE_MODE_INVALID", "不支持的管道执行方式", qid=qid)
                    source = by_qid.get(q["pipe"]["from"])
                    if not source or source["qid"] == qid:
                        report.add("structural", "PIPE_SOURCE_INVALID", "管道来源不存在或引用自身", qid=qid)
                    elif any(c not in {o["code"] for o in source["options"]} for c in q["pipe"]["exclude_codes"]):
                        report.add("structural", "PIPE_OPTION_MISSING", "管道排除选项不存在", qid=qid)

        pq = data["parse_quality"]
        if pq["summary"]["errors"]:
            report.add("structural", "PARSE_ERRORS", "解析质量报告含阻断错误")
        for issue in pq["issues"]:
            if issue["severity"] in {"error", "warning"}:
                report.add("structural" if issue["severity"] == "error" else "semantic", issue["code"], issue["message"], severity=issue["severity"], refs=issue["source_refs"])
        if scope == "global":
            self._dependencies(questions, report)
            self._quota(data.get("quota"), by_qid, aliases, report)
            self._coverage(document_index, sources, used_refs, by_qid, report)
        return report.finish()

    def _raw_condition(self, condition, report, *, qid=None, alias_map=None):
        """保守捕捉常见的半截解析，不把原文中的复合条件当作单条件。"""
        import re
        raw = condition.get("raw", "")
        parsed = condition.get("parsed", {})
        raw_refs = set(re.findall(r"\b([A-Z]+\d+(?:-\d+)?)\s*[=≠]", raw))
        raw_refs = {(alias_map or {}).get(ref, ref) for ref in raw_refs}
        parsed_refs = {obj["qid"] for obj, _ in _walk(parsed) if isinstance(obj.get("qid"), str)}
        if raw_refs - parsed_refs or (re.search(r"且|或者|\band\b|\bor\b", raw, re.I) and parsed.get("operator") not in {"and", "or"}):
            report.add("structural", "PARTIAL_CONDITION", "条件原文与结构化结果不一致，可能只解析了部分条件", qid=qid)

    def _dependencies(self, questions, report):
        """仅在合并后检查依赖环；前向引用本身合法。"""
        ids = {q["qid"] for q in questions}
        dependencies = {}
        for q in questions:
            refs = {obj["qid"] for obj, _ in _walk(q["respondent_condition"]["parsed"]) if isinstance(obj.get("qid"), str)}
            if q["pipe"]:
                refs.add(q["pipe"]["from"])
            dependencies[q["qid"]] = refs & ids
        ready = deque(qid for qid, refs in dependencies.items() if not refs)
        visited = set()
        consumers = {qid: set() for qid in ids}
        for qid, refs in dependencies.items():
            for ref in refs:
                consumers[ref].add(qid)
        while ready:
            qid = ready.popleft()
            visited.add(qid)
            for consumer in consumers[qid]:
                dependencies[consumer].discard(qid)
                if not dependencies[consumer]:
                    ready.append(consumer)
        if ids - visited:
            report.add("structural", "DEPENDENCY_CYCLE", "题目条件或管道存在循环依赖: " + ", ".join(sorted(ids - visited)))

    def _condition(self, condition, targets, report, *, qid=None):
        if not isinstance(condition, dict):
            report.add("structural", "CONDITION_INVALID", "条件必须是对象", qid=qid)
            return
        op = condition.get("operator")
        if not isinstance(op, str):
            report.add("structural", "CONDITION_INVALID", "条件缺少有效操作符", qid=qid)
            return
        if op in {"and", "or"}:
            children = condition.get("conditions")
            if not isinstance(children, list) or not children:
                report.add("structural", "CONDITION_INVALID", "复合条件没有有效子条件", qid=qid)
            else:
                for child in children:
                    self._condition(child, targets, report, qid=qid)
            return
        if op == "all":
            return
        if op not in {"equals", "not_equals", "in", "not_in", "in_range", "selected", "none_selected", "all_selected"}:
            report.add("structural", "UNRESOLVED_CONDITION", "条件未解析或操作符不支持", qid=qid)
            return
        ref = condition.get("qid")
        if not isinstance(ref, str) or ref not in targets:
            report.add("structural", "CONDITION_TARGET_MISSING", f"条件引用的题号不存在: {ref}", qid=qid)
            return
        options = targets[ref]["options"]
        allowed = {o["code"] if o["code"] is not None else o["text"] for o in options}
        value = condition.get("value", condition.get("option_codes"))
        if op == "in_range":
            if not isinstance(value, list) or len(value) != 2 or not all(str(v).isdigit() for v in value) or int(value[0]) > int(value[1]):
                report.add("structural", "CONDITION_RANGE_INVALID", "条件区间无效", qid=qid)
                return
            lo, hi = int(value[0]), int(value[1])
            if hi - lo > len(allowed):
                report.add("structural", "CONDITION_OPTION_MISSING", "条件区间超出选项范围", qid=qid)
                return
            values = [str(v) for v in range(lo, hi + 1)]
        else:
            values = value if isinstance(value, list) else [value]
        if not values or any(not isinstance(v, (str, int, float)) or str(v) not in allowed for v in values):
            report.add("structural", "CONDITION_OPTION_MISSING", "条件引用的选项不存在或值为空", qid=qid)

    def _condition_syntax(self, condition, report, *, qid=None):
        op = condition.get("operator")
        if not isinstance(op, str) or op not in {"all", "and", "or", "equals", "not_equals", "in", "not_in", "in_range", "selected", "none_selected", "all_selected"}:
            report.add("structural", "CONDITION_INVALID", "条件必须使用operator=equals/not_equals等标准名称，不能使用eq/neq", qid=qid)
            return
        if op == "all":
            return
        if op in {"and", "or"}:
            children = condition.get("conditions")
            if not isinstance(children, list) or not children or any(not isinstance(child, dict) for child in children):
                report.add("structural", "CONDITION_INVALID", "复合条件需要非空conditions对象列表", qid=qid)
                return
            for child in children:
                self._condition_syntax(child, report, qid=qid)
            return
        if not isinstance(condition.get("qid"), str) or not condition["qid"] or ("value" not in condition and "option_codes" not in condition):
            report.add("structural", "CONDITION_INVALID", "条件必须包含qid和value（或option_codes），不能使用left/right/field", qid=qid)

    def _quota(self, quota, by_qid, aliases, report, *, scope="global"):
        if not quota:
            return
        keys = [dimension["key"] for dimension in quota["dimensions"]]
        if any(not key.strip() for key in keys) or len(keys) != len(set(keys)):
            report.add("structural", "QUOTA_DIMENSION_INVALID", "配额维度编号为空或重复，不能重复计入抽样")
        tolerance = quota["tolerance"]
        if tolerance["mode"] not in {"upper_only", "lower_only", "symmetric"}:
            report.add("structural", "TOLERANCE_MODE_INVALID", "容差模式须明确为upper_only、lower_only或symmetric，不能猜测")
        if tolerance["value"] is not None and not 0 <= tolerance["value"] <= 1:
            report.add("structural", "TOLERANCE_VALUE_INVALID", "容差使用0到1的小数，例如3%为0.03，不是3")
        targets = dict(by_qid)
        alias_map = {q["qid"]: key for key, group in aliases.items() for q in group}
        for key, group in aliases.items():
            if key not in targets:
                options = {o["option_id"]: o for q in group for o in q["options"]}
                targets[key] = {"options": list(options.values())}
        for dimension in quota["dimensions"]:
            if dimension["soft_quota_value"] is not None and not 0 <= dimension["soft_quota_value"] <= 1:
                report.add("structural", "TOLERANCE_VALUE_INVALID", "软配额容差使用0到1的小数，例如3%为0.03")
            values = []
            for bucket in dimension["buckets"]:
                value = bucket["quota"]
                if isinstance(value, (int, float)):
                    values.append(value)
                    if not 0 <= value <= 1:
                        report.add("structural", "QUOTA_VALUE_INVALID", "比例配额必须位于 0 到 1")
                elif not isinstance(value, str) or not value.strip():
                    report.add("structural", "QUOTA_VALUE_INVALID", "配额值缺失")
                else:
                    import re
                    if not re.fullmatch(r"(?:>=|<=|>|<|≥|≤|≠)\s*\d+(?:\.\d+)?%", value):
                        report.add("structural", "UNRESOLVED_QUOTA", "配额表达式尚不支持")
                conditions = bucket["rules"] or ([bucket["condition"]] if bucket["condition"] else [])
                if not conditions:
                    report.add("structural", "QUOTA_CONDITION_MISSING", "配额桶缺少判断条件")
                for condition in conditions:
                    if scope == "section":
                        self._condition_syntax(condition["parsed"], report)
                    else:
                        self._raw_condition(condition, report, alias_map=alias_map)
                        self._condition(condition["parsed"], targets, report)
            if values and len(values) == len(dimension["buckets"]) and abs(sum(values) - 1) > 1e-6:
                report.add("semantic", "QUOTA_SUM_MISMATCH", "配额合计不等于 1，保留原值，需确认分配策略", severity="warning")

    def _coverage(self, index, sources, used_refs, by_qid, report):
        if not isinstance(index, dict):
            report.add("coverage", "DOCUMENT_INDEX_MISSING", "没有原始文档索引，不能确认覆盖情况", severity="warning")
            return
        try:
            bundle = DocumentBundle.model_validate({k: index[k] for k in ("documents", "registry", "warnings") if k in index})
            if bundle.registry != sources:
                raise ValueError("索引与校验注册表不一致")
        except (ValueError, TypeError) as exc:
            report.add("structural", "DOCUMENT_INDEX_INVALID", str(exc))
            return
        if not bundle.documents:
            report.add("coverage", "EMPTY_DOCUMENT_INDEX", "文档索引没有输入文件")
        for missing in bundle.check_references():
            report.add("structural", "BLOCK_SOURCE_MISSING", f"内容块引用不存在: {missing['source_id']}")
        warnings = list(bundle.warnings) + [w for d in bundle.documents for w in d.warnings]
        seen = set()
        for warning in warnings:
            key = str(warning)
            if key in seen:
                continue
            seen.add(key)
            severity = warning.get("severity", "warning")
            if severity != "info":
                report.add("coverage", warning.get("code", "READER_WARNING"), warning.get("message", "读取结果待核对"), severity="error" if severity == "error" else "warning", refs=warning.get("source_refs", []))
        for sid, entry in sources.items():
            if entry.kind == "image" and entry.location.get("status") == "unrecognized":
                report.add("semantic", "UNRECOGNIZED_IMAGE", "图片内容未识别，不能默认与问卷无关", severity="warning", refs=[sid])
        dispositions = index.get("content_dispositions", [])
        if not isinstance(dispositions, list):
            report.add("coverage", "DISPOSITION_INVALID", "内容分类必须是列表")
            dispositions = []
        for item in dispositions:
            if not isinstance(item, dict) or item.get("role") not in {"context", "ignore"} or not isinstance(item.get("reason"), str) or not item["reason"].strip():
                report.add("coverage", "DISPOSITION_INVALID", "非题目内容分类缺少明确原因")
                continue
            refs = item.get("source_refs")
            if not isinstance(refs, list) or not refs or any(not isinstance(s, str) or s not in sources for s in refs):
                report.add("coverage", "DISPOSITION_SOURCE_INVALID", "非题目内容引用不存在")
                continue
            import re
            suspicious = any(re.search(r"(?:^|\s)[A-Z]{1,3}\d+(?:-\d+)?(?:\s|[.、:：])|未选.*终止|选.*终止", sources[s].raw_text) for s in refs)
            if item["role"] == "ignore" or suspicious:
                report.add("semantic", "CONTENT_DISPOSITION_PENDING", "被标为非题目的内容需确认，不能自动丢弃", severity="warning", refs=refs)
            used_refs.update(refs)
        for doc in bundle.documents:
            for block in doc.blocks:
                refs = set(block.source_refs) | {sid for row in block.cell_sources or [] for sid in row}
                nonempty = {sid for sid in refs if sid in sources and sources[sid].raw_text.strip()}
                uncovered = nonempty - used_refs
                if uncovered:
                    report.add("coverage", "UNCOVERED_CONTENT", "部分原文尚未对应到问卷，需核对或在后续识别中解释", severity="warning", refs=sorted(uncovered), path=block.block_id)
        expected_questions = index.get("question_index", [])
        if not isinstance(expected_questions, list):
            report.add("coverage", "QUESTION_INDEX_INVALID", "题目索引必须是列表")
            return
        for expected in expected_questions:
            if not isinstance(expected, dict) or not expected.get("qid"):
                report.add("coverage", "QUESTION_INDEX_INVALID", "题目索引格式无效")
            elif expected["qid"] not in by_qid:
                report.add("coverage", "QUESTION_MISSING", f"结构索引中的题目未提取: {expected['qid']}", refs=expected.get("source_refs", []))
