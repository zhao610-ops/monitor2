"""Schema 2.0 问卷数据模型 + 旧版（1.0）到新版的适配器。

与 survey_parser.py（Schema 1.0）并存：
- 1.0 的问卷把证据直接写成 Excel 的 {sheet, cell}；
- 2.0 把「位置」收敛到来源注册表（DocumentBundle.registry），
  问卷里只保留 source_refs 编号，不再附一份可冲突的 location。

结构合法与可执行分离：带 unresolved 的草稿可以保存，但 is_executable() 为 False。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.utils.document_model import Document, DocumentBundle, SourceEntry

_SCHEMA_PATH = Path(__file__).parent / "questionnaire_v2.schema.json"

# v1 题型全集 + 2.0 新增的两种
QUESTION_TYPES = (
    "instruction", "single_choice", "multiple_choice", "ranking", "multi_rank",
    "matrix_scale", "matrix_single", "piped", "open_ended", "unresolved",
)


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- #
# 元信息 / 章节
# --------------------------------------------------------------------------- #
class MetaV2(_Base):
    schema_version: str = "2.0"
    parser_version: str = ""  # 来源解析器版本（含旧版 provenance）
    source_files: list[str] = Field(default_factory=list)
    parsed_at: str | None = None
    survey_title: str | None = None
    survey_intro: str | None = None


class SectionV2(_Base):
    id: str
    title: str = ""
    section_ref: str = ""
    source_refs: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# 题目
# --------------------------------------------------------------------------- #
class ConditionV2(_Base):
    raw: str = ""
    parsed: dict[str, Any] = Field(default_factory=dict)


class RoutingRuleV2(_Base):
    when: dict[str, Any] = Field(default_factory=dict)  # {operator, option_codes?, option_ids?}
    action: str = "terminate"


class OptionOrderingV2(_Base):
    mode: str = "as_listed"  # "as_listed" | "randomized"
    fixed_bottom_codes: list[str] = Field(default_factory=list)


class OptionAttrV2(_Base):
    fixed_bottom: bool = False
    exclusive: bool = False
    open_end: bool = False


class OptionV2(_Base):
    option_id: str = ""
    code: str | None = None
    text: str = ""
    attr: OptionAttrV2 = Field(default_factory=OptionAttrV2)
    source_refs: list[str] = Field(default_factory=list)
    group: str | None = None
    tier: str | None = None


class SubQuestionV2(_Base):
    code: str = ""
    text: str | None = None
    options: list[OptionV2] = Field(default_factory=list)
    source_refs: list[str] = Field(default_factory=list)


class RowV2(_Base):
    code: str = ""
    text: str = ""
    source_refs: list[str] = Field(default_factory=list)


class ScaleV2(_Base):
    min: int = 1
    max: int = 5
    min_label: str = ""
    max_label: str = ""


class PipeV2(_Base):
    from_: str | None = Field(default=None, alias="from")  # "from" 是保留字
    mode: str = "for_each_selected"
    placeholder: str = ""
    exclude_codes: list[str] = Field(default_factory=list)

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    @field_validator("mode", mode="before")
    @classmethod
    def normalize_mode(cls, value):
        """将不改变执行语义的模型同义词收敛为内部标准名。

        ``loop`` / ``for_each`` 在问卷语境中都表示“对每个已选项依次
        提问”，不能因为命名差异阻断一个已完整保留来源与题干的管道题。
        其他未知值仍原样保留，交给校验器阻断，避免猜测新的执行语义。
        """
        aliases = {
            "loop": "for_each_selected",
            "for_each": "for_each_selected",
            "for_each_option": "for_each_selected",
            "foreach_selected": "for_each_selected",
        }
        return aliases.get(str(value).strip().lower(), value)


class PlaceholderV2(_Base):
    text: str = ""
    source_refs: list[str] = Field(default_factory=list)


class EvidenceRefV2(_Base):
    source_id: str = ""
    role: str = ""  # "placeholder" | "options_source"


class OutlineV2(_Base):
    text: str | None = None
    note: str | None = None
    coarse_type: str | None = None
    source_refs: list[str] = Field(default_factory=list)
    conflict: bool = False


class UnresolvedV2(_Base):
    reason: str = ""
    raw: str = ""
    source_refs: list[str] = Field(default_factory=list)


class QuestionV2(_Base):
    qid: str
    section_id: str = ""
    type: str = "unresolved"
    text: str = ""
    respondent_condition: ConditionV2 = Field(default_factory=ConditionV2)
    routing_rules: list[RoutingRuleV2] = Field(default_factory=list)
    quota_key: str | None = None
    source_refs: list[str] = Field(default_factory=list)
    max_selections: int | None = None
    option_ordering: OptionOrderingV2 | None = None
    options: list[OptionV2] = Field(default_factory=list)
    sub_questions: list[SubQuestionV2] = Field(default_factory=list)
    rows: list[RowV2] = Field(default_factory=list)
    scale: ScaleV2 | None = None
    pipe: PipeV2 | None = None
    placeholder: PlaceholderV2 | None = None
    options_source: str | None = None
    merge_status: str | None = None
    evidence_refs: list[EvidenceRefV2] = Field(default_factory=list)
    outline: OutlineV2 | None = None
    unresolved: UnresolvedV2 | None = None


# --------------------------------------------------------------------------- #
# 配额 / 城市
# --------------------------------------------------------------------------- #
class ToleranceV2(_Base):
    mode: str = "upper_only"
    value: float | None = None
    raw: str | None = None


class BucketV2(_Base):
    name: str = ""
    quota: float | str | None = None
    condition: ConditionV2 | None = None
    rules: list[ConditionV2] = Field(default_factory=list)
    note: str | None = None
    source_refs: list[str] = Field(default_factory=list)


class DimensionV2(_Base):
    key: str = ""
    type: str = "marginal"  # "marginal" | "minimum" | "cross"
    soft_quota: bool = False
    soft_quota_value: float | None = None
    soft_quota_raw: str | None = None
    buckets: list[BucketV2] = Field(default_factory=list)
    source_refs: list[str] = Field(default_factory=list)


class QuotaV2(_Base):
    design_sample_size: int | None = None
    simulation_sample_size: None = None
    quota_scaling_method: None = None
    tolerance: ToleranceV2 = Field(default_factory=ToleranceV2)
    dimensions: list[DimensionV2] = Field(default_factory=list)


class CityTierV2(_Base):
    tier: str = ""
    cities: list[str] = Field(default_factory=list)
    source_refs: list[str] = Field(default_factory=list)


class CitiesV2(_Base):
    source: str = ""
    source_refs: list[str] = Field(default_factory=list)
    tiers: list[CityTierV2] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# 解析质量
# --------------------------------------------------------------------------- #
class ParseQualitySummaryV2(_Base):
    sections_parsed: int = 0
    questions_parsed: int = 0
    errors: int = 0
    warnings: int = 0
    info: int = 0
    notes: int = 0


class ParseQualityIssueV2(_Base):
    code: str = ""
    severity: str = "info"  # "warning" | "info" | "error"
    message: str = ""
    resolution: str = ""
    source_refs: list[str] = Field(default_factory=list)
    context: dict[str, Any] = Field(default_factory=dict)  # 保留无法解析的原始 sheet/cell 等


class ParseQualityNoteV2(_Base):
    code: str = ""
    message: str = ""
    source_refs: list[str] = Field(default_factory=list)
    context: dict[str, Any] = Field(default_factory=dict)


class ParseQualityV2(_Base):
    summary: ParseQualitySummaryV2 = Field(default_factory=ParseQualitySummaryV2)
    issues: list[ParseQualityIssueV2] = Field(default_factory=list)
    notes: list[ParseQualityNoteV2] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# 顶层
# --------------------------------------------------------------------------- #
class QuestionnaireV2(_Base):
    meta: MetaV2 = Field(default_factory=MetaV2)
    sections: list[SectionV2] = Field(default_factory=list)
    questions: list[QuestionV2] = Field(default_factory=list)
    quota: QuotaV2 | None = None
    cities: CitiesV2 | None = None
    parse_quality: ParseQualityV2 = Field(default_factory=ParseQualityV2)

    def is_executable(self, *, bundle: DocumentBundle | None = None, document_index: dict | None = None) -> bool:
        """未完成来源与全局校验时保守拒绝；不信任可过期的错误汇总计数。"""
        if bundle is None or document_index is None:
            return False
        from app.services.questionnaire_validator import QuestionnaireValidator
        try:
            DocumentBundle.model_validate(bundle.model_dump(mode="json"))
            return QuestionnaireValidator().validate(self, document_index, bundle.registry).status == "pass"
        except (ValueError, TypeError):
            return False


# --------------------------------------------------------------------------- #
# 旧版适配器
# --------------------------------------------------------------------------- #
class _SourceResolver:
    """把 1.0 的 {sheet, cell} 证据解析到 bundle 注册表里的 source_id。

    - 先由 meta.source_file 确定所属文件（唯一匹配才解析）。
    - 无法确定所属文件 / 来源不存在 / 同一文件内歧义 → 记录问题，返回空，不编造。
    """

    def __init__(self, bundle: DocumentBundle, source_file: str | None):
        self.bundle = bundle
        self.source_file = source_file
        self.issues: list[ParseQualityIssueV2] = []
        self._owner = self._resolve_owner()
        self._index = self._build_index() if self._owner is not None else {}

    def _resolve_owner(self) -> Document | None:
        docs = [d for d in self.bundle.documents if d.file_name == self.source_file]
        if not self.source_file or not docs:
            self._record(
                "OWNER_FILE_MISSING",
                f"来源文件未在 bundle 中找到：{self.source_file!r}",
            )
            return None
        if len(docs) > 1:
            self._record(
                "OWNER_FILE_AMBIGUOUS",
                f"来源文件重名，无法唯一确定所属：{self.source_file!r}",
            )
            return None
        return docs[0]

    def _build_index(self) -> dict[tuple[str, str], list[SourceEntry]]:
        idx: dict[tuple[str, str], list[SourceEntry]] = {}
        for entry in self._owner.registry.values():
            if entry.kind == "cell":
                key = (entry.location.get("sheet"), entry.location.get("cell"))
                idx.setdefault(key, []).append(entry)
        return idx

    def resolve(self, sheet: Any, cell: Any) -> list[str]:
        if self._owner is None:
            return []
        matches = self._index.get((sheet, cell), [])
        if len(matches) == 1:
            return [matches[0].source_id]
        if not matches:
            self._record(
                "SOURCE_MISSING",
                f"来源不存在：{sheet!r} {cell!r}",
                context={"sheet": sheet, "cell": cell},
            )
        else:
            self._record(
                "SOURCE_AMBIGUOUS",
                f"来源歧义：{sheet!r} {cell!r} 命中 {len(matches)} 处",
                context={"sheet": sheet, "cell": cell},
            )
        return []

    def _record(self, code: str, message: str, context: dict[str, Any] | None = None) -> None:
        self.issues.append(
            ParseQualityIssueV2(
                code=code,
                severity="error",
                message=message,
                resolution="保留问题，不编造引用",
                context=context or {},
            )
        )


def _resolve_evidence(resolver: _SourceResolver, evidence: Any) -> list[str]:
    if not isinstance(evidence, dict):
        return []
    return resolver.resolve(evidence.get("sheet"), evidence.get("cell"))


def _evidence_refs(resolver: _SourceResolver, refs: Any) -> list[EvidenceRefV2]:
    out: list[EvidenceRefV2] = []
    for ref in refs or []:
        ids = resolver.resolve(ref.get("sheet"), ref.get("cell"))
        if ids:
            out.append(EvidenceRefV2(source_id=ids[0], role=ref.get("role", "")))
    return out


def adapt_legacy_questionnaire(old: dict, bundle: DocumentBundle) -> QuestionnaireV2:
    """把 Schema 1.0 问卷 + bundle 注册表转换为 2.0。语义字段原样保留，不改含义。"""
    source_file = (old.get("meta") or {}).get("source_file")
    resolver = _SourceResolver(bundle, source_file)

    # 章节来源是大纲的位置；题目占位符必须使用题目自己的详表来源。
    sections: list[SectionV2] = []
    for s in old.get("sections", []):
        sections.append(
            SectionV2(
                id=s.get("id", ""),
                title=s.get("title", ""),
                section_ref=s.get("section_ref", ""),
                source_refs=resolver.resolve(s.get("source_sheet"), s.get("header_cell")),
            )
        )

    questions: list[QuestionV2] = []
    for q in old.get("questions", []):
        sheet_for_placeholder = (q.get("evidence") or {}).get("sheet")

        options: list[OptionV2] = []
        for o in q.get("options", []):
            attr = o.get("attr") or {}
            options.append(
                OptionV2(
                    option_id=o.get("option_id", ""),
                    code=o.get("code"),
                    text=o.get("text", ""),
                    attr=OptionAttrV2(
                        fixed_bottom=bool(attr.get("fixed_bottom")),
                        exclusive=bool(attr.get("exclusive")),
                        open_end=bool(attr.get("open_end")),
                    ),
                    source_refs=_resolve_evidence(resolver, o.get("evidence")),
                    group=o.get("group"),
                    tier=o.get("tier"),
                )
            )

        sub_questions: list[SubQuestionV2] = []
        for sq in q.get("sub_questions", []):
            sub_questions.append(
                SubQuestionV2(
                    code=sq.get("code", ""),
                    text=sq.get("text"),
                    options=[
                        OptionV2(
                            option_id=o.get("option_id", ""),
                            code=o.get("code"),
                            text=o.get("text", ""),
                            attr=OptionAttrV2(
                                fixed_bottom=bool((o.get("attr") or {}).get("fixed_bottom")),
                                exclusive=bool((o.get("attr") or {}).get("exclusive")),
                                open_end=bool((o.get("attr") or {}).get("open_end")),
                            ),
                            source_refs=_resolve_evidence(resolver, o.get("evidence")),
                            group=o.get("group"),
                            tier=o.get("tier"),
                        )
                        for o in sq.get("options", [])
                    ],
                    source_refs=_resolve_evidence(resolver, sq.get("evidence")),
                )
            )

        rows = [
            RowV2(
                code=r.get("code", ""),
                text=r.get("text", ""),
                source_refs=_resolve_evidence(resolver, r.get("evidence")),
            )
            for r in q.get("rows", [])
        ]

        scale = q.get("scale")
        scale_v2 = (
            ScaleV2(
                min=scale.get("min", 1),
                max=scale.get("max", 5),
                min_label=scale.get("min_label", ""),
                max_label=scale.get("max_label", ""),
            )
            if scale
            else None
        )

        pipe = q.get("pipe")
        pipe_v2 = (
            PipeV2(
                from_=pipe.get("from"),
                mode=pipe.get("mode", "for_each_selected"),
                placeholder=pipe.get("placeholder", ""),
                exclude_codes=pipe.get("exclude_codes", []),
            )
            if pipe
            else None
        )

        placeholder = q.get("placeholder")
        placeholder_v2 = (
            PlaceholderV2(
                text=placeholder.get("text", ""),
                source_refs=resolver.resolve(sheet_for_placeholder, placeholder.get("cell")),
            )
            if placeholder
            else None
        )

        outline = q.get("outline")
        outline_v2 = (
            OutlineV2(
                text=outline.get("text"),
                note=outline.get("note"),
                coarse_type=outline.get("coarse_type"),
                source_refs=_resolve_evidence(resolver, outline.get("evidence")),
                conflict=bool(outline.get("conflict")),
            )
            if outline
            else None
        )

        ordering = q.get("option_ordering")
        option_ordering_v2 = (
            OptionOrderingV2(
                mode=ordering.get("mode", "as_listed"),
                fixed_bottom_codes=ordering.get("fixed_bottom_codes", []),
            )
            if ordering
            else None
        )

        condition = q.get("respondent_condition") or {}
        questions.append(
            QuestionV2(
                qid=q.get("qid", ""),
                section_id=q.get("section_id", ""),
                type=q.get("type", "unresolved"),
                text=q.get("text", ""),
                respondent_condition=ConditionV2(
                    raw=condition.get("raw", ""),
                    parsed=condition.get("parsed") or {},
                ),
                routing_rules=[
                    RoutingRuleV2(
                        when=r.get("when") or {},
                        action=r.get("action", "terminate"),
                    )
                    for r in q.get("routing_rules", [])
                ],
                quota_key=q.get("quota_key"),
                source_refs=_resolve_evidence(resolver, q.get("evidence")),
                max_selections=q.get("max_selections"),
                option_ordering=option_ordering_v2,
                options=options,
                sub_questions=sub_questions,
                rows=rows,
                scale=scale_v2,
                pipe=pipe_v2,
                placeholder=placeholder_v2,
                options_source=q.get("options_source"),
                merge_status=q.get("merge_status"),
                evidence_refs=_evidence_refs(resolver, q.get("evidence_refs")),
                outline=outline_v2,
            )
        )

    # 配额
    quota = old.get("quota")
    quota_v2 = None
    if quota:
        tolerance = quota.get("tolerance") or {}
        dimensions: list[DimensionV2] = []
        for d in quota.get("dimensions", []):
            buckets: list[BucketV2] = []
            for b in d.get("buckets", []):
                condition = b.get("condition")
                buckets.append(
                    BucketV2(
                        name=b.get("name", ""),
                        quota=b.get("quota"),
                        condition=(
                            ConditionV2(raw=condition.get("raw", ""), parsed=condition.get("parsed") or {})
                            if condition
                            else None
                        ),
                        rules=[
                            ConditionV2(raw=c.get("raw", ""), parsed=c.get("parsed") or {})
                            for c in b.get("rules", [])
                        ],
                        note=b.get("note"),
                        source_refs=_resolve_evidence(resolver, b.get("evidence")),
                    )
                )
            dimensions.append(
                DimensionV2(
                    key=d.get("key", ""),
                    type=d.get("type", "marginal"),
                    soft_quota=bool(d.get("soft_quota")),
                    soft_quota_value=d.get("soft_quota_value"),
                    soft_quota_raw=d.get("soft_quota_raw"),
                    buckets=buckets,
                    source_refs=_resolve_evidence(resolver, d.get("evidence")),
                )
            )
        quota_v2 = QuotaV2(
            design_sample_size=quota.get("design_sample_size"),
            simulation_sample_size=None,
            quota_scaling_method=None,
            tolerance=ToleranceV2(
                mode=tolerance.get("mode", "upper_only"),
                value=tolerance.get("value"),
                raw=tolerance.get("raw"),
            ),
            dimensions=dimensions,
        )

    # 城市
    cities = old.get("cities")
    cities_v2 = None
    if cities:
        tiers = [
            CityTierV2(
                tier=t.get("tier", ""),
                cities=t.get("cities", []),
                source_refs=_resolve_evidence(resolver, t.get("evidence")),
            )
            for t in cities.get("tiers", [])
        ]
        cities_v2 = CitiesV2(
            source=cities.get("source", ""),
            source_refs=_resolve_evidence(resolver, cities.get("evidence")),
            tiers=tiers,
        )

    # 解析质量
    pq = old.get("parse_quality") or {}
    summary = pq.get("summary") or {}
    issues: list[ParseQualityIssueV2] = []
    for i in pq.get("issues", []):
        loc = i.get("location") or {}
        ids = resolver.resolve(loc.get("sheet"), loc.get("cell")) if loc.get("sheet") and loc.get("cell") else []
        issues.append(
            ParseQualityIssueV2(
                code=i.get("code", ""),
                severity=i.get("severity", "info"),
                message=i.get("message", ""),
                resolution=i.get("resolution", ""),
                source_refs=ids,
                context={"sheet": loc.get("sheet"), "cell": loc.get("cell")},
            )
        )
    notes: list[ParseQualityNoteV2] = []
    for n in pq.get("notes", []):
        loc = n.get("location") or {}
        ids = resolver.resolve(loc.get("sheet"), loc.get("cell")) if loc.get("sheet") and loc.get("cell") else []
        notes.append(
            ParseQualityNoteV2(
                code=n.get("code", ""),
                message=n.get("message", ""),
                source_refs=ids,
                context={"sheet": loc.get("sheet"), "cell": loc.get("cell")},
            )
        )

    # 追加适配器自身的来源解析问题
    issues.extend(resolver.issues)
    summary_v2 = ParseQualitySummaryV2(
        sections_parsed=summary.get("sections_parsed", 0),
        questions_parsed=summary.get("questions_parsed", 0),
        errors=max(summary.get("errors", 0), sum(i.severity == "error" for i in issues)),
        warnings=sum(i.severity == "warning" for i in issues),
        info=summary.get("info", 0),
        notes=summary.get("notes", 0),
    )

    meta = old.get("meta") or {}
    return QuestionnaireV2(
        meta=MetaV2(
            schema_version="2.0",
            parser_version=meta.get("parser_version", ""),
            source_files=[source_file] if source_file else [],
            parsed_at=meta.get("parsed_at"),
            survey_title=meta.get("survey_title"),
            survey_intro=meta.get("survey_intro"),
        ),
        sections=sections,
        questions=questions,
        quota=quota_v2,
        cities=cities_v2,
        parse_quality=ParseQualityV2(summary=summary_v2, issues=issues, notes=notes),
    )


# --------------------------------------------------------------------------- #
# 校验入口（与 survey_parser.validate_questionnaire 对应）
# --------------------------------------------------------------------------- #
def validate_questionnaire_v2(questionnaire: QuestionnaireV2 | dict) -> list[dict]:
    """用 Schema 2.0 校验序列化后的问卷，返回问题列表（空 = 通过）。"""
    import jsonschema

    schema = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    validator = jsonschema.Draft7Validator(schema)
    data = questionnaire.model_dump(by_alias=True, mode="json") if isinstance(questionnaire, QuestionnaireV2) else questionnaire
    return [
        {"scope": "schema", "path": "/".join(str(p) for p in e.path), "message": e.message}
        for e in sorted(validator.iter_errors(data), key=lambda e: "/".join(str(p) for p in e.path))
    ]
