"""独立文件管线：读取、策略选择、项目范围缓存、原子写入四份产物。"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
from datetime import datetime, timezone
from uuid import uuid4

from app.utils.readers import read_documents
from app.utils.readers.base import READER_VERSION, DocumentReadError
from app.utils.document_model import DocumentBundle, build_document_index
from app.utils.questionnaire_v2 import QuestionnaireV2
from app.utils.market_context import MarketContext
from app.services.questionnaire_validator import QuestionnaireValidator, ValidationReport, VALIDATOR_VERSION
from .questionnaire_understander import QuestionnaireUnderstander
from .questionnaire_pipeline_types import (
    PipelineOptions, ExecutionTrace, UnderstandResult, PipelineError, PIPELINE_VERSION,
    PROMPT_VERSION, ADAPTER_VERSION, json_text,
)

# 只对已验收样例的精确内容/位置指纹走快速路径；近似布局一律走通用 AI。
KNOWN_TEMPLATE_FINGERPRINT = "70b24ff5b6d092a772a7a73a193074c5832a3b57efc2d6b87dac494a43031966"


def fingerprint(bundle):
    rows = [(e.kind, e.location, e.raw_text) for e in bundle.registry.values() if e.raw_text.strip()]
    return hashlib.sha256(json_text(rows).encode("utf-8")).hexdigest()


def effective_strategy(bundle, options):
    if options.force_ai:
        return "forced_ai"
    known = len(bundle.documents) == 1 and bundle.documents[0].format == "xlsx" and fingerprint(bundle) == KNOWN_TEMPLATE_FINGERPRINT
    if options.strategy == "template" and not known:
        raise PipelineError("TEMPLATE_NOT_MATCHED", "输入不匹配已验收模板，请使用 auto 或 ai")
    return "template" if options.strategy != "ai" and known else "ai"


def cache_key(files, options, strategy, model_id, provider_id):
    payload = {"files": files, "options": options.model_dump(mode="json"), "effective_strategy": strategy,
        "schema_version": "2.0", "pipeline_version": PIPELINE_VERSION, "prompt_version": PROMPT_VERSION,
        "reader_version": READER_VERSION, "validator_version": VALIDATOR_VERSION, "adapter_version": ADAPTER_VERSION,
        "model_id": model_id, "provider_id": provider_id}
    return hashlib.sha256(json_text(payload).encode("utf-8")).hexdigest()


def _file_manifest(paths):
    result = []
    for path in paths:
        digest = hashlib.sha256()
        with Path(path).open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        result.append({"name": Path(path).name, "sha256": digest.hexdigest()})
    return result


def _write_json(path, value):
    """临时文件权限默认 0600；只替换本管线自己的目标文件。"""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=".pending-", suffix=".json", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def _load_cache(path):
    try:
        if path.stat().st_size > 150 * 1024 * 1024:
            return None
        with path.open(encoding="utf-8") as stream:
            stored = json.load(stream)
        expected = hashlib.sha256(json_text(stored["result"]).encode("utf-8")).hexdigest()
        if stored["checksum"] != expected:
            return None
        result = UnderstandResult.model_validate(stored["result"])
        bundle = DocumentBundle.model_validate({k: result.document_index[k] for k in ("documents", "registry", "warnings")})
        if result.questionnaire.questions:
            check = QuestionnaireValidator().validate(result.questionnaire, result.document_index, bundle.registry)
            if check.status == "block":
                return None
        return result if result.exit_code in (0, 1) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def run_pipeline(input_paths, output_dir, *, options=None, llm_factory=None, model_id=None, provider_id=None, progress=None):
    """输出到新的运行子目录，不覆盖历史结果；返回（结果，运行目录）。"""
    options = options or PipelineOptions()
    if model_id is None or provider_id is None:
        from app.config import Config
        model_id = model_id or Config.LLM_MODEL_NAME
        provider_id = provider_id or hashlib.sha256((Config.LLM_BASE_URL or "").encode()).hexdigest()
    if llm_factory is None:
        from app.utils.llm_client import LLMClient
        llm_factory = LLMClient
    output = Path(output_dir).resolve()
    run_dir = output / (datetime.now(timezone.utc).strftime("run_%Y%m%dT%H%M%S_") + uuid4().hex[:10])
    run_dir.mkdir(parents=True, exist_ok=False, mode=0o700)
    bundle = DocumentBundle()
    result = None
    key = ""
    strategy = "forced_ai" if options.force_ai else options.strategy
    try:
        if progress:
            progress({"stage": "read", "file_count": len(input_paths)})
        bundle = read_documents(input_paths)
        files = _file_manifest(input_paths)
        strategy = effective_strategy(bundle, options)
        key = cache_key(files, options, strategy, model_id, provider_id)
        cache_path = output / ".cache" / (key + ".json")
        if not options.force_ai:
            result = _load_cache(cache_path)
        if result is not None:
            original_trace = result.execution.model_dump(mode="json")
            result.document_index["cached_execution"] = original_trace
            result.execution = ExecutionTrace(effective_strategy=strategy, model_id=model_id, cache_hit=True, cache_key=key,
                validation_status=result.validation.status, events=[{"stage": "cache_hit"}])
            if progress:
                progress({"stage": "cache_hit"})
        else:
            legacy = None
            if strategy == "template":
                from app.utils.survey_parser import parse_survey
                legacy = parse_survey(str(input_paths[0]))
            # 客户端延迟到真正需要 AI 时才初始化；模板路径也可构建市场上下文。
            class LazyClient:
                model = model_id
                def __init__(self):
                    self._inner = None
                    self._timeout = options.request_timeout

                def configure_timeout(self, timeout):
                    self._timeout = timeout

                def chat_json(self, **kwargs):
                    if self._inner is None:
                        try:
                            self._inner = llm_factory()
                        except ValueError as exc:
                            raise PipelineError("MODEL_CONFIG_INVALID", "模型配置无效，请检查 API 配置") from exc
                    if hasattr(self._inner, "client") and hasattr(self._inner.client, "with_options"):
                        self._inner.client = self._inner.client.with_options(timeout=self._timeout, max_retries=0)
                    return self._inner.chat_json(**kwargs)

            result = QuestionnaireUnderstander(LazyClient(), options=options, model_id=model_id, progress=progress).run(bundle, effective_strategy=strategy, legacy=legacy)
            if files != _file_manifest(input_paths):
                raise PipelineError("INPUT_CHANGED", "处理期间输入文件发生变化，请重新运行")
            result.execution.cache_key = key
            if not options.force_ai and result.exit_code in (0, 1):
                value = result.model_dump(by_alias=True, mode="json")
                _write_json(cache_path, {"checksum": hashlib.sha256(json_text(value).encode("utf-8")).hexdigest(), "result": value})
    except (DocumentReadError, PipelineError, OSError, ValueError) as exc:
        code = getattr(exc, "code", "PIPELINE_SETUP_FAILED")
        message = str(exc) if isinstance(exc, (DocumentReadError, PipelineError)) else "运行配置或文件处理失败，请检查输入及输出目录"
        report = ValidationReport()
        report.add("structural", code, message)
        result = UnderstandResult(questionnaire=QuestionnaireV2(), market_context=MarketContext(draft=True),
            document_index=build_document_index(bundle), validation=report.finish(),
            execution=ExecutionTrace(effective_strategy=strategy, model_id=model_id, error_code=code, cache_key=key, validation_status="block"))
    for name, content in result.artifacts().items():
        _write_json(run_dir / name, content)
    if progress:
        progress({"stage": "complete", "status": result.validation.status, "exit_code": result.exit_code})
    return result, run_dir
