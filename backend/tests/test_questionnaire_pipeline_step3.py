"""第三步离线测试：固定模型响应、重试、缓存、预算及四份产物。"""
import copy
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from app.services.questionnaire_understander import QuestionnaireUnderstander
from app.services.questionnaire_pipeline import run_pipeline, cache_key, effective_strategy
from app.services.questionnaire_pipeline_types import PipelineOptions, ExecutionTrace, ModelSession, PipelineError
from app.services.market_context_builder import MarketContextBuilder
from app.utils.readers import read_documents


class FixedModel:
    """仅服务于固定两题样例；不是生产解析器。"""
    model = "offline-fixed-model"
    def __init__(self, fault=None):
        self.calls = []
        self.fault = fault
        self.failed = False

    def chat_json(self, *, messages, **kwargs):
        payload = json.loads(messages[-1]["content"])
        self.calls.append(copy.deepcopy(payload))
        if self.fault == "network":
            raise RuntimeError("敏感服务商回显不得出现在产物中")
        if "blocks" in payload:
            if self.fault == "invalid_plan":
                return {"doc_types": [], "units": []}
            sources = [s for block in payload["blocks"] for s in block["sources"]]
            units, active = [], None
            for source in sources:
                text = source["text"]
                if text.startswith(("S1", "S2")):
                    active = {"kind": "question", "qid": text[:2], "title": text, "source_refs": [], "reason": "题目及选项"}
                    units.append(active)
                if active is None:
                    units.append({"kind": "context", "title": "问卷标题", "source_refs": [source["source_id"]], "reason": "原始标题"})
                else:
                    active["source_refs"].append(source["source_id"])
            return {"doc_types": [{"doc_id": d, "doc_type": "blank_questionnaire", "reason": "固定测试问卷"} for d in sorted({b["doc_id"] for b in payload["blocks"]})], "units": units}
        if "unit" in payload:
            qid = payload["unit"]["qid"]
            refs = payload["unit"]["source_refs"]
            options = [{"option_id": qid + "_" + str(i), "code": str(i), "text": payload["sources"][sid], "source_refs": [sid]} for i, sid in enumerate(refs[1:], 1)]
            question = {"qid": qid, "section_id": payload["section_id"], "type": "single_choice", "text": payload["sources"][refs[0]], "source_refs": [refs[0]],
                "respondent_condition": {"raw": "所有人", "parsed": {"operator": "all"}}, "options": options}
            if qid == "S1" and self.fault in {"retry", "always_bad"} and (not self.failed or self.fault == "always_bad"):
                question["options"] = []
                self.failed = True
            if self.fault == "hallucinated_source":
                question["source_refs"] = ["invented"]
            return {"questions": [question], "quota": None}
        sid = next(iter(payload["sources"]))
        nature = "feature_exists" if self.fault == "bad_fact" else "questionnaire_statement"
        return {"provided": [{"item_id": "i1", "content": "该问卷研究测试产品的消费者选择", "basis": [sid], "source_type": "provided", "nature": nature}], "inferred": [], "assumptions": [], "draft": False}


@pytest.fixture
def survey(tmp_path):
    path = tmp_path / "问卷.txt"
    path.write_text("测试产品问卷\nS1 您更喜欢哪个品牌？\n1 品牌A\n2 品牌B\nS2 您是否愿意购买？\n1 愿意\n2 不愿意\n", encoding="utf-8")
    return path


def run_fixed(survey, tmp_path, model=None, **kwargs):
    model = model or FixedModel()
    result, directory = run_pipeline([survey], tmp_path / "runs", options=PipelineOptions(**kwargs),
        llm_factory=lambda: model, model_id=model.model, provider_id="offline")
    return result, directory, model


def test_two_pass_complete_and_four_artifacts(survey, tmp_path):
    result, directory, model = run_fixed(survey, tmp_path)
    assert result.exit_code == 0, result.model_dump()
    assert [q.qid for q in result.questionnaire.questions] == ["S1", "S2"]
    assert result.market_context.provided[0].source_type == "provided"
    assert [call["stage"] for call in result.execution.calls] == ["structure", "extract", "extract", "market_context"]
    assert {p.name for p in directory.iterdir()} == {"questionnaire.json", "market_context.json", "document_index.json", "parse_quality.json"}
    report = json.loads((directory / "parse_quality.json").read_text(encoding="utf-8"))
    assert report["exit_code"] == 0
    assert "测试产品" in (directory / "questionnaire.json").read_text(encoding="utf-8")


def test_local_retry_only_repeats_failed_question(survey, tmp_path):
    result, _, model = run_fixed(survey, tmp_path, FixedModel("retry"))
    assert result.exit_code == 0, result.model_dump()
    targets = [c["unit"]["qid"] for c in model.calls if "unit" in c]
    assert targets == ["S1", "S1", "S2"]


@pytest.mark.parametrize("fault", ["always_bad", "hallucinated_source", "invalid_plan", "bad_fact"])
def test_bad_content_preserved_or_blocked(survey, tmp_path, fault):
    result, directory, model = run_fixed(survey, tmp_path, FixedModel(fault), max_retries=1)
    assert result.exit_code == 2, result.model_dump()
    assert result.market_context.draft
    assert (directory / "document_index.json").exists()
    assert len(result.execution.calls) <= 10


def test_provider_error_is_runtime_failure_without_leaking_echo(survey, tmp_path):
    result, directory, _ = run_fixed(survey, tmp_path, FixedModel("network"))
    assert result.exit_code == 3
    assert result.execution.error_code == "MODEL_REQUEST_FAILED"
    assert "敏感服务商回显" not in (directory / "parse_quality.json").read_text(encoding="utf-8")


def test_cache_hit_and_forced_ai_bypass(survey, tmp_path):
    first, first_dir, model = run_fixed(survey, tmp_path)
    count = len(model.calls)
    second, second_dir, model = run_fixed(survey, tmp_path, model)
    assert second.execution.cache_hit and not second.execution.calls
    assert count == len(model.calls)
    assert first_dir != second_dir
    third, _, model = run_fixed(survey, tmp_path, model, force_ai=True)
    assert not third.execution.cache_hit
    assert third.execution.effective_strategy == "forced_ai"
    assert len(model.calls) > count


def test_cache_corruption_is_not_reused(survey, tmp_path):
    first, _, model = run_fixed(survey, tmp_path)
    cache = tmp_path / "runs" / ".cache" / (first.execution.cache_key + ".json")
    cache.write_text('{"checksum":"wrong","result":{}}', encoding="utf-8")
    second, _, _ = run_fixed(survey, tmp_path, model)
    assert not second.execution.cache_hit
    assert second.exit_code == 0


def test_cache_key_changes_with_order_language_and_strategy():
    files = [{"name": "a", "sha256": "1"}, {"name": "b", "sha256": "2"}]
    base = cache_key(files, PipelineOptions(), "ai", "model", "provider")
    variants = [cache_key(list(reversed(files)), PipelineOptions(), "ai", "model", "provider"),
        cache_key(files, PipelineOptions(language="en"), "ai", "model", "provider"),
        cache_key(files, PipelineOptions(), "template", "model", "provider"),
        cache_key(files, PipelineOptions(), "ai", "another-model", "provider")]
    assert all(v != base for v in variants)


def test_call_budget_is_enforced(survey, tmp_path):
    result, _, model = run_fixed(survey, tmp_path, max_calls=1)
    assert result.exit_code == 3 and result.execution.error_code == "CALL_BUDGET"
    assert len(model.calls) == 1


def test_known_template_fingerprint_and_force_route():
    path = Path(__file__).parent / "fixtures" / "【益普索】凯迪仕智能门锁问卷-20260708V2(1).xlsx"
    bundle = read_documents([path])
    assert effective_strategy(bundle, PipelineOptions()) == "template"
    assert effective_strategy(bundle, PipelineOptions(force_ai=True)) == "forced_ai"


def test_template_mismatch_does_not_call_model(survey, tmp_path):
    result, _, model = run_fixed(survey, tmp_path, strategy="template")
    assert result.exit_code == 3 and result.execution.error_code == "TEMPLATE_NOT_MATCHED"
    assert not model.calls


def test_existing_answers_stop_before_ai(tmp_path):
    path = tmp_path / "answers.csv"
    path.write_text("respondent_id,S1,S2\n001,1,2\n002,2,1", encoding="utf-8")
    result, _, model = run_fixed(path, tmp_path)
    assert result.exit_code == 1 and not model.calls
    assert result.market_context.draft


def test_docx_through_generic_ai_path(tmp_path):
    path = tmp_path / "different.docx"
    lines = ["测试产品问卷", "S1 您更喜欢哪个品牌？", "1 品牌A", "2 品牌B", "S2 您是否愿意购买？", "1 愿意", "2 不愿意"]
    xml = '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>' + ''.join(f'<w:p><w:r><w:t>{line}</w:t></w:r></w:p>' for line in lines) + '</w:body></w:document>'
    with ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", xml.encode("utf-8"))
    result, _, _ = run_fixed(path, tmp_path, force_ai=True)
    assert result.exit_code == 0, result.model_dump()
    assert len(result.questionnaire.questions) == 2


@pytest.mark.parametrize("case", ["ghost", "cycle", "wrong_type", "pretend_fact"])
def test_market_context_evidence_and_fact_guards(case):
    session = ModelSession(FixedModel(), PipelineOptions(), ExecutionTrace())
    builder = MarketContextBuilder(session)
    raw = {"provided": [{"item_id": "i1", "content": "问卷明确提及", "basis": ["s1"], "source_type": "provided", "nature": "questionnaire_statement"}]}
    item = raw["provided"][0]
    if case == "ghost":
        item["basis"] = ["missing"]
    elif case == "cycle":
        item["basis"] = ["inferred:i1"]
    elif case == "wrong_type":
        item["source_type"] = "inferred"
    else:
        item["nature"] = "feature_exists"
    with pytest.raises(ValueError):
        builder._validate(raw, {"s1"}, "c1.")


def test_cli_writes_failure_report_without_network(tmp_path):
    from cli.understand_questionnaire import main
    assert main([str(tmp_path / "missing.txt"), "--output-dir", str(tmp_path / "runs")]) == 3
    assert list((tmp_path / "runs").glob("run_*/parse_quality.json"))


def test_market_receives_full_intro_not_just_question_summary(survey, tmp_path):
    result, _, model = run_fixed(survey, tmp_path)
    payload = model.calls[-1]
    assert payload["context_source_refs"]
    assert "测试产品问卷" in payload["sources"].values()
    assert len(payload["questions"]) == 2
    assert all(len(q["options"]) == 2 for q in payload["questions"])


def test_empty_market_context_is_not_success():
    builder = MarketContextBuilder(ModelSession(FixedModel(), PipelineOptions(), ExecutionTrace()))
    with pytest.raises(ValueError, match="为空"):
        builder._validate({}, {"s1"}, "c1.")


def test_oversized_block_does_not_call_model_or_truncate(tmp_path):
    path = tmp_path / "large.txt"
    original = "S1 请评价产品" + "原文" * 1500
    path.write_text(original, encoding="utf-8")
    result, _, model = run_fixed(path, tmp_path, max_input_chars=2000)
    assert result.exit_code == 3
    assert result.execution.error_code == "BLOCK_TOO_LARGE"
    assert not model.calls
    assert any(e["raw_text"] == original for e in result.document_index["registry"].values())


def test_model_receives_deadline_bounded_timeout():
    class TimedModel(FixedModel):
        def configure_timeout(self, timeout):
            self.timeout = timeout
    model = TimedModel()
    session = ModelSession(model, PipelineOptions(total_timeout=10, request_timeout=60), ExecutionTrace())
    session.call("test", "1", "固定测试", {"sources": {"s1": "文字"}})
    assert 0 < model.timeout <= 5


def test_cache_hit_does_not_initialize_model(survey, tmp_path):
    first, _, _ = run_fixed(survey, tmp_path)
    def forbidden():
        pytest.fail("缓存命中不应初始化模型或要求API密钥")
    second, _ = run_pipeline([survey], tmp_path / "runs", llm_factory=forbidden,
        model_id="offline-fixed-model", provider_id="offline")
    assert first.exit_code == second.exit_code == 0
    assert second.execution.cache_hit


def test_multiple_windows_keep_question_continuation(survey):
    bundle = read_documents([survey])
    class ContinuationModel:
        def __init__(self):
            self.calls = []
        def chat_json(self, *, messages, **kwargs):
            payload = json.loads(messages[-1]["content"])
            self.calls.append(payload)
            return {"doc_types": [{"doc_id": "f1", "doc_type": "blank_questionnaire" if len(self.calls) == 1 else "unknown"}],
                "units": [{"kind": "question", "qid": "S1", "source_refs": [s["source_id"] for b in payload["blocks"] for s in b["sources"]]}]}
    model = ContinuationModel()
    understander = QuestionnaireUnderstander(model)
    original = understander._pack(bundle)[0]
    understander._pack = lambda _: [original[:3], original[3:]]
    units, types = understander._plan(bundle, ModelSession(model, PipelineOptions(), ExecutionTrace()))
    assert model.calls[1]["preceding_units"][0]["qid"] == "S1"
    assert len(units) == 1
    assert len(units[0].source_refs) == len(bundle.registry)
    assert types[0].doc_type == "blank_questionnaire"


def test_quota_tolerance_conflict_never_silently_overwrites():
    from app.utils.questionnaire_v2 import QuestionnaireV2, QuotaV2
    questionnaire = QuestionnaireV2()
    merge = QuestionnaireUnderstander._merge_quota
    merge(questionnaire, QuotaV2(tolerance={"value": 0.03, "raw": "+3%"}))
    with pytest.raises(PipelineError, match="容差冲突"):
        merge(questionnaire, QuotaV2(tolerance={"value": 0.05, "raw": "+5%"}))
    assert questionnaire.quota.tolerance.value == 0.03


def test_city_attachments_merge_with_evidence_and_reject_conflict():
    from app.utils.questionnaire_v2 import QuestionnaireV2, CitiesV2
    questionnaire = QuestionnaireV2()
    merge = QuestionnaireUnderstander._merge_cities
    merge(questionnaire, CitiesV2(tiers=[{"tier": "一线", "cities": ["上海"], "source_refs": ["s1"]}]))
    merge(questionnaire, CitiesV2(tiers=[{"tier": "一线", "cities": ["深圳"], "source_refs": ["s2"]}]))
    assert questionnaire.cities.tiers[0].cities == ["上海", "深圳"]
    assert questionnaire.cities.tiers[0].source_refs == ["s1", "s2"]
    with pytest.raises(PipelineError, match="层级冲突"):
        merge(questionnaire, CitiesV2(tiers=[{"tier": "二线", "cities": ["上海"]}]))


def test_known_template_end_to_end_preserves_all_questions(tmp_path):
    path = Path(__file__).parent / "fixtures" / "【益普索】凯迪仕智能门锁问卷-20260708V2(1).xlsx"
    result, _, model = run_fixed(path, tmp_path)
    assert result.execution.effective_strategy == "template"
    assert len(result.questionnaire.questions) == 41
    assert result.exit_code == 1, result.validation.model_dump()
    assert result.market_context.draft
    assert not any("blocks" in call or "unit" in call for call in model.calls)
    assert any(issue.code == "SOURCE_CONFLICT" for issue in result.validation.semantic)


def test_questionnaire_and_separate_city_attachment_are_both_kept(survey, tmp_path):
    attachment = tmp_path / "城市配额.txt"
    attachment.write_text("城市配额附件：一线城市为上海、深圳", encoding="utf-8")
    class AttachmentModel(FixedModel):
        def chat_json(self, *, messages, **kwargs):
            payload = json.loads(messages[-1]["content"])
            if "blocks" in payload:
                main = {**payload, "blocks": [b for b in payload["blocks"] if b["doc_id"] == "f1"]}
                plan = super().chat_json(messages=[{"content": json.dumps(main, ensure_ascii=False)}])
                refs = [s["source_id"] for b in payload["blocks"] if b["doc_id"] == "f2" for s in b["sources"]]
                plan["doc_types"].append({"doc_id": "f2", "doc_type": "quota_attachment"})
                plan["units"].append({"kind": "quota", "title": "城市配额附件", "source_refs": refs})
                return plan
            if "unit" in payload and payload["unit"]["kind"] == "quota":
                self.calls.append(payload)
                return {"questions": [], "quota": None, "cities": {"tiers": [
                    {"tier": "一线", "cities": ["上海", "深圳"], "source_refs": payload["unit"]["source_refs"]}]}}
            return super().chat_json(messages=messages, **kwargs)
    model = AttachmentModel()
    result, _ = run_pipeline([survey, attachment], tmp_path / "runs", llm_factory=lambda: model,
        model_id=model.model, provider_id="offline")
    assert result.exit_code == 0, result.validation.model_dump()
    assert len(result.document_index["documents"]) == 2
    assert result.questionnaire.cities.tiers[0].cities == ["上海", "深圳"]
    assert model.calls[-1]["cities"]["tiers"][0]["cities"] == ["上海", "深圳"]
