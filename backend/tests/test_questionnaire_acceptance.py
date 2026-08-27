"""第四步验收：防止来源覆盖冒充完整性，核对复杂题及真实模板基线。"""
import copy
import json
from pathlib import Path

import pytest

from app.services.questionnaire_understander import QuestionnaireUnderstander, PlanUnit
from app.services.questionnaire_pipeline_types import ModelSession, PipelineOptions, ExecutionTrace
from app.services.questionnaire_validator import QuestionnaireValidator
from app.utils.questionnaire_v2 import QuestionnaireV2
from app.utils.readers import read_documents

FIXTURE_DIR = Path(__file__).parent / "fixtures"
EXPECTED_QIDS = ["S1", "S2", "S3-1", "S3-2", "A1", "B1", "B2", "C1", "C1-1", "D1"]


def assert_synthetic_acceptance(questionnaire):
    """人工预先定义的验收点，可用于检查独立命令的真实模型产物。"""
    data = questionnaire.model_dump(by_alias=True, mode="json") if isinstance(questionnaire, QuestionnaireV2) else questionnaire
    questions = {q["qid"]: q for q in data["questions"]}
    assert [q["qid"] for q in data["questions"]] == EXPECTED_QIDS
    expected_types = ["single_choice", "multiple_choice", "single_choice", "single_choice", "ranking", "matrix_scale", "matrix_single", "multi_rank", "piped", "open_ended"]
    assert [q["type"] for q in data["questions"]] == expected_types
    for qid, codes in {"S1": ["1", "2", "3"], "S2": ["1", "3", "99"], "S3-1": ["1", "2"],
        "S3-2": ["1", "2"], "A1": ["1", "2", "5"], "C1": ["1", "2", "99"]}.items():
        assert [o["code"] for o in questions[qid]["options"]] == codes, qid
    assert any(rule["action"] == "terminate" and "3" in rule["when"].get("option_codes", []) for rule in questions["S1"]["routing_rules"])
    for qid in ("S2", "C1"):
        q = questions[qid]
        assert q["max_selections"] == 2
        assert q["option_ordering"]["mode"] == "randomized"
        last = next(o for o in q["options"] if o["code"] == "99")
        assert last["attr"]["exclusive"] and last["attr"]["fixed_bottom"]
    for qid, value in (("S3-1", "1"), ("S3-2", "2")):
        assert questions[qid]["quota_key"] == "S3"
        assert questions[qid]["respondent_condition"]["parsed"] == {"qid": "S1", "operator": "equals", "value": value}
    scale = questions["B1"]["scale"]
    assert (scale["min"], scale["max"], scale["min_label"], scale["max_label"]) == (1, 5, "完全不困扰", "非常困扰")
    assert [row["text"] for row in questions["B1"]["rows"]] == ["电量不足", "携带不便"]
    assert len(questions["B2"]["sub_questions"]) == 2
    assert all([o["code"] for o in sub["options"]] == ["1", "2"] for sub in questions["B2"]["sub_questions"])
    pipe = questions["C1-1"]["pipe"]
    assert pipe["from"] == "C1" and pipe["mode"] == "for_each_selected" and pipe["exclude_codes"] == ["99"]
    assert questions["C1-1"]["respondent_condition"]["parsed"] == {"qid": "C1", "operator": "not_equals", "value": "99"}
    assert data["quota"]["design_sample_size"] == 100
    assert data["quota"]["simulation_sample_size"] is None
    assert data["quota"]["tolerance"]["mode"] == "upper_only" and data["quota"]["tolerance"]["value"] == 0.03
    dims = {d["key"]: d for d in data["quota"]["dimensions"]}
    assert [b["quota"] for b in dims["S1"]["buckets"]] == [0.5, 0.5]
    assert [b["quota"] for b in dims["S3"]["buckets"]] == [0.4, 0.6]
    assert {city for tier in data["cities"]["tiers"] for city in tier["cities"]} == {"上海", "深圳", "青岛", "合肥"}


def option(code, text, sid):
    return {"option_id": "o_" + str(code), "code": code, "text": text, "source_refs": [sid]}


class ExtractModel:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def chat_json(self, *, messages, **kwargs):
        self.calls.append(json.loads(messages[-1]["content"]))
        return copy.deepcopy(self.result)


@pytest.fixture
def extraction_case(tmp_path):
    path = tmp_path / "选项完整性.txt"
    path.write_text("S1 您更喜欢什么？\n1 品牌A\n3 品牌B\n99 都不选（排他，置底）\nS2 您愿意购买吗？", encoding="utf-8")
    bundle = read_documents([path])
    refs = list(bundle.registry)
    unit = PlanUnit(kind="question", qid="S1", source_refs=refs[:4])
    question = {"qid": "S1", "section_id": "s", "type": "single_choice", "text": "您更喜欢什么？",
        "respondent_condition": {"raw": "所有人", "parsed": {"operator": "all"}}, "source_refs": refs[:4],
        "options": [option("1", "品牌A", refs[1]), option("3", "品牌B", refs[2]), option("99", "都不选", refs[3])]}
    return bundle, unit, question, refs


def extract(bundle, unit, question):
    model = ExtractModel({"questions": [question]})
    engine = QuestionnaireUnderstander(model, options=PipelineOptions(max_retries=0))
    result = engine._extract(unit, "s", bundle, ModelSession(model, engine.options, ExecutionTrace()))
    return result.questions[0]


def test_parent_source_coverage_cannot_hide_missing_option(extraction_case):
    bundle, unit, question, refs = extraction_case
    question["options"].pop(1)
    assert extract(bundle, unit, question).type == "unresolved"


def test_pipe_mode_semantic_alias_is_normalized_without_relaxing_unknown_values():
    """模型常把“依次插入”写成 loop，保存前应规范为可执行内部值。"""
    piped = QuestionnaireV2.model_validate({
        "meta": {"schema_version": "2.0"},
        "sections": [{"id": "s", "title": "示例"}],
        "questions": [{
            "qid": "C1-1", "section_id": "s", "type": "piped", "text": "为什么？",
            "source_refs": ["f1.line.000001"],
            "pipe": {"from": "C1", "mode": "loop", "placeholder": "【选项】"},
        }],
        "parse_quality": {},
    })
    assert piped.questions[0].pipe.mode == "for_each_selected"


def test_missing_code_cannot_be_silently_renumbered(extraction_case):
    bundle, unit, question, refs = extraction_case
    question["options"][1]["code"] = "2"
    assert extract(bundle, unit, question).type == "unresolved"


def test_evidence_ref_cannot_escape_current_unit(extraction_case):
    bundle, unit, question, refs = extraction_case
    question["evidence_refs"] = [{"source_id": refs[-1], "role": "options_source"}]
    assert extract(bundle, unit, question).type == "unresolved"


def test_correct_gapped_options_still_parse(extraction_case):
    bundle, unit, question, refs = extraction_case
    assert extract(bundle, unit, question).type == "single_choice"


def test_short_question_text_cannot_bypass_option_coverage(extraction_case):
    bundle, unit, question, refs = extraction_case
    question["text"] = "品牌"
    question["options"].pop(1)
    assert extract(bundle, unit, question).type == "unresolved"


def test_retry_feedback_identifies_the_missing_source(extraction_case):
    bundle, unit, question, refs = extraction_case
    class RepairModel(ExtractModel):
        def chat_json(self, *, messages, **kwargs):
            result = super().chat_json(messages=messages, **kwargs)
            if len(self.calls) == 1:
                result["questions"][0]["options"].pop(1)
            return result
    model = RepairModel({"questions": [question]})
    engine = QuestionnaireUnderstander(model, options=PipelineOptions(max_retries=1))
    trace = ExecutionTrace()
    result = engine._extract(unit, "s", bundle, ModelSession(model, engine.options, trace))
    assert result.questions[0].type == "single_choice" and len(model.calls) == 2
    assert refs[2] in model.calls[1]["validation_feedback"]["message"]
    assert "编码 3" in model.calls[1]["validation_feedback"]["message"]
    assert trace.events[1]["stage"] == "unit_validation_failed"


@pytest.mark.parametrize("condition", [
    {"operator": "eq", "left": "S1", "right": "1"},
    {"operator": "eq", "field": "S1", "value": "2"},
    {"operator": "equals", "left": "S1", "right": "1"},
])
def test_real_model_condition_shapes_fail_before_global_stage(extraction_case, condition):
    bundle, unit, question, refs = extraction_case
    question["respondent_condition"] = {"raw": "S1=1", "parsed": condition}
    assert extract(bundle, unit, question).type == "unresolved"


def test_pydantic_retry_feedback_contains_fields_not_response_body(extraction_case):
    bundle, unit, question, refs = extraction_case
    class RepairModel(ExtractModel):
        def chat_json(self, *, messages, **kwargs):
            result = super().chat_json(messages=messages, **kwargs)
            if len(self.calls) == 1:
                result["questions"][0]["answer_type"] = "不应回显的模型原始值"
            return result
    model = RepairModel({"questions": [question]})
    engine = QuestionnaireUnderstander(model, options=PipelineOptions(max_retries=1))
    result = engine._extract(unit, "s", bundle, ModelSession(model, engine.options, ExecutionTrace()))
    assert result.questions[0].type == "single_choice"
    feedback = json.dumps(model.calls[1]["validation_feedback"], ensure_ascii=False)
    assert "answer_type" in feedback and "不应回显的模型原始值" not in feedback


@pytest.mark.parametrize("value,mode,ratio", [(3, "upper_only", 0.5), (0.03, "upward_only", 0.5), (0.03, "upper_only", 50)])
def test_percentage_unit_errors_are_blocked_without_auto_conversion(value, mode, ratio):
    from app.utils.questionnaire_v2 import QuotaV2
    quota = QuotaV2(tolerance={"value": value, "mode": mode}, dimensions=[{"key": "S1", "buckets": [
        {"name": "A", "quota": ratio, "condition": {"raw": "S1=1", "parsed": {"qid": "S1", "operator": "equals", "value": "1"}}}]}])
    before = quota.model_dump()
    report = QuestionnaireValidator().validate_quota_section(quota)
    assert report.status == "block"
    assert quota.model_dump() == before


def test_quota_retries_locally_instead_of_waiting_for_entire_questionnaire(tmp_path):
    path = tmp_path / "quota.txt"
    path.write_text("S1=1配额50%；S1=2配额50%；软配额+3%", encoding="utf-8")
    bundle = read_documents([path])
    refs = list(bundle.registry)
    quota = {"tolerance": {"mode": "upper_only", "value": 0.03}, "dimensions": [{"key": "S1", "source_refs": refs, "buckets": [
        {"name": str(i), "quota": 0.5, "source_refs": refs,
            "condition": {"raw": f"S1={i}", "parsed": {"qid": "S1", "operator": "equals", "value": str(i)}}} for i in (1, 2)]}]}
    class RepairModel(ExtractModel):
        def chat_json(self, *, messages, **kwargs):
            result = super().chat_json(messages=messages, **kwargs)
            if len(self.calls) == 1:
                result["quota"]["tolerance"]["value"] = 3
            return result
    model = RepairModel({"quota": quota})
    engine = QuestionnaireUnderstander(model, options=PipelineOptions(max_retries=1))
    result = engine._extract(PlanUnit(kind="quota", source_refs=refs), "s", bundle, ModelSession(model, engine.options, ExecutionTrace()))
    assert result.quota is not None and result.quota.tolerance.value == 0.03
    assert len(model.calls) == 2
    assert model.calls[1]["validation_feedback"]["issues"][0]["code"] == "TOLERANCE_VALUE_INVALID"


def test_cache_preserves_full_index_and_revalidation(tmp_path):
    from app.services.questionnaire_pipeline import run_pipeline
    from app.utils.document_model import DocumentBundle
    paths = [FIXTURE_DIR / "synthetic_complex_questionnaire.md", FIXTURE_DIR / "synthetic_complex_quota.txt"]
    first, _ = run_pipeline(paths, tmp_path / "runs", llm_factory=ComplexModel, model_id="offline", provider_id="offline")
    def forbidden():
        pytest.fail("缓存命中不得调用模型")
    second, directory = run_pipeline(paths, tmp_path / "runs", llm_factory=forbidden, model_id="offline", provider_id="offline")
    assert second.execution.cache_hit and first.exit_code == second.exit_code == 0
    index = json.loads((directory / "document_index.json").read_text(encoding="utf-8"))
    assert len(index["question_index"]) == 10 and index["plan_units"] and index["content_dispositions"]
    bundle = DocumentBundle.model_validate({k: index[k] for k in ("documents", "registry", "warnings")})
    assert QuestionnaireValidator().validate(second.questionnaire, index, bundle.registry).status == "pass"


def test_extraction_cannot_smuggle_unrelated_question(extraction_case):
    bundle, unit, question, refs = extraction_case
    other = {**copy.deepcopy(question), "qid": "Z99"}
    model = ExtractModel({"questions": [question, other]})
    engine = QuestionnaireUnderstander(model, options=PipelineOptions(max_retries=0))
    result = engine._extract(unit, "s", bundle, ModelSession(model, engine.options, ExecutionTrace()))
    assert len(result.questions) == 1 and result.questions[0].type == "unresolved"


@pytest.fixture(scope="module")
def real_template():
    from app.utils.survey_parser import parse_survey
    from app.utils.questionnaire_v2 import adapt_legacy_questionnaire
    path = FIXTURE_DIR / "【益普索】凯迪仕智能门锁问卷-20260708V2(1).xlsx"
    bundle = read_documents([path])
    legacy = parse_survey(str(path))
    return legacy, adapt_legacy_questionnaire(legacy, bundle), bundle


@pytest.mark.parametrize("number", range(41))
def test_each_real_question_preserves_non_provenance_fields(real_template, number):
    legacy, converted, bundle = real_template
    def compare(expected, actual):
        if isinstance(expected, dict):
            for key, value in expected.items():
                if key not in {"evidence", "evidence_refs", "cell", "sheet"}:
                    compare(value, actual[key])
        elif isinstance(expected, list):
            assert len(expected) == len(actual)
            for left, right in zip(expected, actual):
                compare(left, right)
        else:
            assert expected == actual
    compare(legacy["questions"][number], converted.questions[number].model_dump(by_alias=True, mode="json"))
    from app.services.questionnaire_validator import _walk
    for obj, _ in _walk(converted.questions[number].model_dump(by_alias=True, mode="json")):
        assert all(sid in bundle.registry for sid in obj.get("source_refs", []))


def test_real_source_conflicts_remain_pending(real_template):
    from app.utils.document_model import build_document_index
    _, questionnaire, bundle = real_template
    report = QuestionnaireValidator().validate(questionnaire, build_document_index(bundle), bundle.registry)
    assert report.status == "confirm"
    assert {q.qid for q in questionnaire.questions if q.outline and q.outline.conflict} == {"S1", "C4"}
    assert all(q.type != "unresolved" for q in questionnaire.questions)


class ComplexModel:
    """固定响应夹具，只验证管线传输与校验，不代表模型真实理解能力。"""
    def chat_json(self, *, messages, **kwargs):
        payload = json.loads(messages[-1]["content"])
        if "blocks" in payload:
            units, active = [], None
            for block in payload["blocks"]:
                for source in block["sources"]:
                    sid, text = source["source_id"], source["text"]
                    if block["doc_id"] == "f2":
                        if active is None or active["kind"] != "quota":
                            active = {"kind": "quota", "source_refs": [], "title": "配额附件"}
                            units.append(active)
                    else:
                        qid = next((q for q in EXPECTED_QIDS if text.startswith(q + " ")), None)
                        if qid:
                            active = {"kind": "question", "qid": qid, "title": qid, "source_refs": []}
                            units.append(active)
                        elif active is None:
                            active = {"kind": "context", "title": "问卷前言", "reason": "虚构背景声明", "source_refs": []}
                            units.append(active)
                    active["source_refs"].append(sid)
            return {"doc_types": [{"doc_id": "f1", "doc_type": "blank_questionnaire"}, {"doc_id": "f2", "doc_type": "quota_attachment"}], "units": units}
        if "unit" not in payload:
            sid = next(iter(payload["sources"]))
            return {"provided": [{"item_id": "test", "source_type": "provided", "nature": "questionnaire_statement", "content": "软件验收用虚构问卷", "basis": [sid]}]}
        unit = payload["unit"]
        refs = unit["source_refs"]
        text = payload["sources"]
        if unit["kind"] == "quota":
            dims = []
            for key, shares in (("S1", [0.5, 0.5]), ("S3", [0.4, 0.6])):
                dims.append({"key": key, "type": "marginal", "soft_quota": True, "soft_quota_value": 0.03, "source_refs": refs,
                    "buckets": [{"name": str(i), "quota": share, "source_refs": refs,
                        "condition": {"raw": f"{key}={i}", "parsed": {"qid": key, "operator": "equals", "value": str(i)}}} for i, share in enumerate(shares, 1)]})
            return {"quota": {"design_sample_size": 100, "tolerance": {"mode": "upper_only", "value": 0.03, "raw": "+3%"}, "dimensions": dims},
                "cities": {"source_refs": refs, "tiers": [{"tier": "一线", "cities": ["上海", "深圳"], "source_refs": refs},
                    {"tier": "二线", "cities": ["青岛", "合肥"], "source_refs": refs}]}}
        qid = unit["qid"]
        q = {"qid": qid, "section_id": payload["section_id"], "type": "single_choice", "text": text[refs[0]], "source_refs": refs,
            "respondent_condition": {"raw": "所有人", "parsed": {"operator": "all"}}}
        if qid in {"S1", "S2", "S3-1", "S3-2", "A1", "C1"}:
            q["options"] = []
            for sid in refs[1:]:
                code, body = text[sid].split(" ", 1)
                item = option(code, body, sid)
                if code == "99":
                    item["attr"] = {"exclusive": True, "fixed_bottom": True}
                q["options"].append(item)
        if qid == "S1":
            q["routing_rules"] = [{"when": {"operator": "selected", "option_codes": ["3"]}, "action": "terminate"}]
        elif qid in {"S2", "C1"}:
            q.update(type="multiple_choice" if qid == "S2" else "multi_rank", max_selections=2,
                option_ordering={"mode": "randomized", "fixed_bottom_codes": ["99"]})
        elif qid in {"S3-1", "S3-2"}:
            value = qid[-1]
            q.update(quota_key="S3", respondent_condition={"raw": f"S1={value}", "parsed": {"qid": "S1", "operator": "equals", "value": value}})
        elif qid == "A1":
            q["type"] = "ranking"
        elif qid == "B1":
            q.update(type="matrix_scale", scale={"min": 1, "max": 5, "min_label": "完全不困扰", "max_label": "非常困扰"},
                rows=[{"code": text[s].split(" ", 1)[0], "text": text[s].split(" ", 1)[1], "source_refs": [s]} for s in refs[1:]])
        elif qid == "B2":
            sub_questions = []
            for start in (1, 4):
                sid = refs[start]
                sub_questions.append({"code": text[sid].split(" ", 1)[0], "text": text[sid].split(" ", 1)[1], "source_refs": [sid],
                    "options": [option(text[s].split(" ", 1)[0], text[s].split(" ", 1)[1], s) for s in refs[start + 1:start + 3]]})
            q.update(type="matrix_single", sub_questions=sub_questions)
        elif qid == "C1-1":
            q.update(type="piped", pipe={"from": "C1", "mode": "for_each_selected", "placeholder": "【依次插入C1选中选项】", "exclude_codes": ["99"]},
                respondent_condition={"raw": "C1≠99", "parsed": {"qid": "C1", "operator": "not_equals", "value": "99"}})
        elif qid == "D1":
            q["type"] = "open_ended"
        return {"questions": [q]}


@pytest.mark.parametrize("format", ["md", "docx", "html"])
def test_complex_generic_pipeline_matches_predefined_acceptance(tmp_path, format):
    path = FIXTURE_DIR / "synthetic_complex_questionnaire.md"
    if format != "md":
        from html import escape
        from zipfile import ZipFile
        lines = [escape(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        path = tmp_path / ("复杂问卷." + format)
        if format == "docx":
            xml = '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
            xml += "".join(f"<w:p><w:r><w:t>{line}</w:t></w:r></w:p>" for line in lines) + "</w:body></w:document>"
            with ZipFile(path, "w") as archive:
                archive.writestr("word/document.xml", xml.encode("utf-8"))
        else:
            path.write_text("<!doctype html><html><body>" + "".join(f"<p>{line}</p>" for line in lines) + "</body></html>", encoding="utf-8")
    bundle = read_documents([path, FIXTURE_DIR / "synthetic_complex_quota.txt"])
    result = QuestionnaireUnderstander(ComplexModel()).run(bundle)
    assert result.exit_code == 0, result.validation.model_dump()
    assert_synthetic_acceptance(result.questionnaire)
    assert [c["stage"] for c in result.execution.calls].count("extract") == 11
    assert result.document_index["plan_units"]
    assert result.document_index["content_dispositions"]
    assert [item["qid"] for item in result.document_index["question_index"]] == EXPECTED_QIDS
    assert len(result.document_index["ai_classifications"]) == 2


@pytest.mark.parametrize("qid,field", [("B1", "rows"), ("B2", "sub_questions")])
def test_parent_source_coverage_cannot_hide_missing_matrix_row(qid, field):
    class MissingRowModel(ComplexModel):
        def chat_json(self, *, messages, **kwargs):
            result = super().chat_json(messages=messages, **kwargs)
            if result.get("questions") and result["questions"][0]["qid"] == qid:
                result["questions"][0][field].pop()
            return result
    bundle = read_documents([FIXTURE_DIR / "synthetic_complex_questionnaire.md", FIXTURE_DIR / "synthetic_complex_quota.txt"])
    result = QuestionnaireUnderstander(MissingRowModel(), options=PipelineOptions(max_retries=0)).run(bundle)
    assert result.exit_code == 2


def test_duplicate_quota_dimension_is_blocked():
    class DuplicateQuotaModel(ComplexModel):
        def chat_json(self, *, messages, **kwargs):
            result = super().chat_json(messages=messages, **kwargs)
            if result.get("quota"):
                result["quota"]["dimensions"].append(copy.deepcopy(result["quota"]["dimensions"][0]))
            return result
    bundle = read_documents([FIXTURE_DIR / "synthetic_complex_questionnaire.md", FIXTURE_DIR / "synthetic_complex_quota.txt"])
    result = QuestionnaireUnderstander(DuplicateQuotaModel(), options=PipelineOptions(max_retries=0)).run(bundle)
    assert result.exit_code == 2


def test_explicit_shared_quota_key_cannot_be_omitted():
    class MissingKeyModel(ComplexModel):
        def chat_json(self, *, messages, **kwargs):
            result = super().chat_json(messages=messages, **kwargs)
            if result.get("questions") and result["questions"][0]["qid"] == "S3-2":
                result["questions"][0].pop("quota_key")
            return result
    bundle = read_documents([FIXTURE_DIR / "synthetic_complex_questionnaire.md", FIXTURE_DIR / "synthetic_complex_quota.txt"])
    result = QuestionnaireUnderstander(MissingKeyModel(), options=PipelineOptions(max_retries=0)).run(bundle)
    assert result.exit_code == 2
    assert next(q for q in result.questionnaire.questions if q.qid == "S3-2").type == "unresolved"


def test_matrix_child_option_cannot_disappear_behind_parent_sources():
    class MissingOptionModel(ComplexModel):
        def chat_json(self, *, messages, **kwargs):
            result = super().chat_json(messages=messages, **kwargs)
            if result.get("questions") and result["questions"][0]["qid"] == "B2":
                result["questions"][0]["sub_questions"][0]["options"].pop()
            return result
    bundle = read_documents([FIXTURE_DIR / "synthetic_complex_questionnaire.md", FIXTURE_DIR / "synthetic_complex_quota.txt"])
    result = QuestionnaireUnderstander(MissingOptionModel(), options=PipelineOptions(max_retries=0)).run(bundle)
    assert result.exit_code == 2


def test_global_repair_replaces_stale_parent_question_index(tmp_path):
    path = tmp_path / "条件拆分.txt"
    path.write_text("S3 条件拆分版本\n1 品牌A\n2 品牌B", encoding="utf-8")
    bundle = read_documents([path])
    refs = list(bundle.registry)
    class SplitRepairModel:
        attempts = 0
        def chat_json(self, *, messages, **kwargs):
            payload = json.loads(messages[-1]["content"])
            if "blocks" in payload:
                return {"doc_types": [{"doc_id": "f1", "doc_type": "blank_questionnaire"}],
                    "units": [{"kind": "question", "qid": "S3", "source_refs": refs}]}
            if "unit" in payload:
                self.attempts += 1
                if self.attempts <= 2:
                    return {"questions": []}
                return {"questions": [{"qid": qid, "section_id": payload["section_id"], "type": "single_choice", "text": "条件拆分版本", "source_refs": refs,
                    "respondent_condition": {"raw": "所有人", "parsed": {"operator": "all"}},
                    "options": [option("1", "品牌A", refs[1]), option("2", "品牌B", refs[2])]} for qid in ("S3-1", "S3-2")]}
            return {"provided": [{"item_id": "i1", "content": "问卷条件拆分版本", "source_type": "provided", "nature": "questionnaire_statement", "basis": [refs[0]]}]}
    result = QuestionnaireUnderstander(SplitRepairModel(), options=PipelineOptions(max_retries=1)).run(bundle)
    assert result.exit_code == 0, result.validation.model_dump()
    assert {item["qid"] for item in result.document_index["question_index"]} == {"S3-1", "S3-2"}
