"""显式启用的真实模型定点验收，仅发送仓库内的虚构问卷。

这不是整条管线重新运行：只验证上次真实运行失败的四题和配额单元。
默认跳过；QUESTIONNAIRE_LIVE_ACCEPTANCE=1 时才调用已配置的模型。
"""
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from app.services.questionnaire_pipeline import _write_json
from app.services.questionnaire_pipeline_types import PipelineOptions, ExecutionTrace, ModelSession
from app.services.questionnaire_understander import QuestionnaireUnderstander, PlanUnit
from app.utils.readers import read_documents


@pytest.mark.skipif(os.environ.get("QUESTIONNAIRE_LIVE_ACCEPTANCE") != "1", reason="真实模型验收需显式启用，默认不联网")
def test_live_failed_units_against_contract():
    from app.utils.llm_client import LLMClient
    fixture = Path(__file__).parent / "fixtures"
    bundle = read_documents([fixture / "synthetic_complex_questionnaire.md", fixture / "synthetic_complex_quota.txt"])
    options = PipelineOptions(force_ai=True, max_calls=10, max_retries=1, request_timeout=90, total_timeout=600, max_output_tokens=8000)
    model = LLMClient()
    trace = ExecutionTrace(effective_strategy="targeted_acceptance", model_id=model.model)
    session = ModelSession(model, options, trace)
    engine = QuestionnaireUnderstander(model, options=options)
    entries = list(bundle.documents[0].registry.values())
    qids = {"S1", "S2", "S3-1", "S3-2", "A1", "B1", "B2", "C1", "C1-1", "D1"}
    results = {}
    passed = False
    output = Path(__file__).resolve().parents[1] / "uploads/questionnaire_runs/acceptance"
    output /= datetime.now(timezone.utc).strftime("targeted_%Y%m%dT%H%M%S_") + uuid4().hex[:8] + ".json"
    try:
        allowed_targets = ("S2", "S3-1", "S3-2", "C1-1", "quota")
        requested_targets = {
            target.strip()
            for target in os.environ.get("QUESTIONNAIRE_LIVE_TARGETS", "").split(",")
            if target.strip()
        }
        if requested_targets - set(allowed_targets):
            raise AssertionError("只允许验收预定义的虚构问卷单元")
        targets = tuple(target for target in allowed_targets if not requested_targets or target in requested_targets)
        for target in targets:
            if target == "quota":
                refs = [s.source_id for s in bundle.documents[1].registry.values() if s.raw_text.strip()]
            else:
                start = next(i for i, s in enumerate(entries) if s.raw_text.startswith(target + " "))
                end = next((i for i in range(start + 1, len(entries)) if any(entries[i].raw_text.startswith(q + " ") for q in qids)), len(entries))
                refs = [s.source_id for s in entries[start:end] if s.raw_text.strip()]
            unit = PlanUnit(kind="quota" if target == "quota" else "question", qid=None if target == "quota" else target, source_refs=refs)
            print(f"真实模型定点验收：{target}", flush=True)
            candidate = engine._extract(unit, "acceptance", bundle, session)
            results[target] = candidate.model_dump(by_alias=True, mode="json")
            if target == "quota":
                assert candidate.quota is not None
                assert candidate.quota.design_sample_size == 100 and candidate.quota.simulation_sample_size is None
                assert candidate.quota.tolerance.mode == "upper_only" and candidate.quota.tolerance.value == 0.03
                dims = {d.key: d for d in candidate.quota.dimensions}
                assert [b.quota for b in dims["S1"].buckets] == [0.5, 0.5]
                assert [b.quota for b in dims["S3"].buckets] == [0.4, 0.6]
                assert candidate.cities is not None
                assert {c for t in candidate.cities.tiers for c in t.cities} == {"上海", "深圳", "青岛", "合肥"}
                continue
            assert len(candidate.questions) == 1
            q = candidate.questions[0]
            assert q.type != "unresolved", q.unresolved
            if target == "S2":
                assert q.type == "multiple_choice" and q.max_selections == 2
                assert [o.code for o in q.options] == ["1", "3", "99"]
                assert q.options[-1].attr.exclusive and q.options[-1].attr.fixed_bottom
            elif target.startswith("S3"):
                assert q.quota_key == "S3"
                assert q.respondent_condition.parsed == {"qid": "S1", "operator": "equals", "value": target[-1]}
            else:
                assert q.type == "piped" and q.pipe.from_ == "C1" and q.pipe.exclude_codes == ["99"]
                assert q.respondent_condition.parsed == {"qid": "C1", "operator": "not_equals", "value": "99"}
        passed = True
    finally:
        _write_json(output, {"mode": "targeted_real_model_acceptance_not_end_to_end", "passed": passed,
            "results": results, "execution": trace.model_dump(mode="json")})
        print(f"定点验收记录：{output}", flush=True)
