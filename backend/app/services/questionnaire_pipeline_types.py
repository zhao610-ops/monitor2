"""第三步的输入配置、执行记录与四份产物契约。"""
from __future__ import annotations

import json
import time
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

from app.services.questionnaire_validator import ValidationReport
from app.utils.market_context import MarketContext
from app.utils.questionnaire_v2 import QuestionnaireV2

PIPELINE_VERSION = "0.3.0"
PROMPT_VERSION = "0.3.0"
ADAPTER_VERSION = "0.2.0"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PipelineOptions(StrictModel):
    language: Literal["zh", "en"] = "zh"
    strategy: Literal["auto", "ai", "template"] = "auto"
    force_ai: bool = False
    max_retries: int = Field(default=2, ge=0, le=5)
    max_calls: int = Field(default=80, ge=1, le=200)
    max_input_chars: int = Field(default=24000, ge=2000, le=200000)
    max_output_tokens: int = Field(default=12000, ge=1000, le=32000)
    request_timeout: float = Field(default=60, gt=0, le=300)
    total_timeout: float = Field(default=900, gt=0, le=3600)
    seed: int = 42


class ExecutionTrace(StrictModel):
    pipeline_version: str = PIPELINE_VERSION
    prompt_version: str = PROMPT_VERSION
    effective_strategy: str = "ai"
    model_id: str = ""
    cache_hit: bool = False
    cache_key: str = ""
    validation_status: str = ""
    calls: list[dict] = Field(default_factory=list)
    events: list[dict] = Field(default_factory=list)
    error_code: str | None = None


class UnderstandResult(StrictModel):
    questionnaire: QuestionnaireV2
    market_context: MarketContext = Field(default_factory=lambda: MarketContext(draft=True))
    document_index: dict
    validation: ValidationReport
    execution: ExecutionTrace

    @property
    def exit_code(self) -> int:
        if self.execution.error_code:
            return 3
        return {"pass": 0, "confirm": 1, "block": 2}[self.validation.status]

    def artifacts(self) -> dict:
        return {
            "questionnaire.json": self.questionnaire.model_dump(by_alias=True, mode="json"),
            "market_context.json": self.market_context.model_dump(mode="json"),
            "document_index.json": self.document_index,
            "parse_quality.json": {
                **self.validation.model_dump(mode="json"),
                "parser_quality": self.questionnaire.parse_quality.model_dump(mode="json"),
                "execution": self.execution.model_dump(mode="json"),
                "exit_code": self.exit_code,
            },
        }


class PipelineError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def json_text(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


class ModelSession:
    """本次运行独占客户端；限制模型调用总数、输出和网络等待，不改全局客户端。"""
    def __init__(self, llm, options: PipelineOptions, trace: ExecutionTrace, progress=None):
        self.llm = llm
        self.options = options
        self.trace = trace
        self.progress = progress
        self.started = time.monotonic()

    def emit(self, stage, **details):
        event = {"stage": stage, **details}
        self.trace.events.append(event)
        if self.progress:
            self.progress(event)

    def call(self, stage: str, target: str, prompt: str, payload: dict, attempt=0) -> dict:
        remaining = self.options.total_timeout - (time.monotonic() - self.started)
        if remaining <= 0:
            raise PipelineError("TIME_BUDGET", "本次问卷处理已达到总时限")
        if len(self.trace.calls) >= self.options.max_calls:
            raise PipelineError("CALL_BUDGET", "本次模型调用次数已达到上限")
        body = json_text(payload)
        if len(body) > self.options.max_input_chars:
            raise PipelineError("INPUT_BUDGET", "单个结构单元超过模型输入限额，未截断原文")
        # 现有客户端的 JSON 能力协商至多额外请求一次；这里关闭 SDK 自动重试。
        if hasattr(self.llm, "client") and hasattr(self.llm.client, "with_options"):
            self.llm.client = self.llm.client.with_options(timeout=min(remaining / 2, self.options.request_timeout), max_retries=0)
        if hasattr(self.llm, "configure_timeout"):
            self.llm.configure_timeout(min(remaining / 2, self.options.request_timeout))
        record = {"stage": stage, "target": target, "attempt": attempt, "input_chars": len(body)}
        self.trace.calls.append(record)
        self.emit(stage, target=target, attempt=attempt, call_number=len(self.trace.calls))
        start = time.monotonic()
        try:
            result = self.llm.chat_json(messages=[{"role": "system", "content": prompt}, {"role": "user", "content": body}],
                temperature=0, max_tokens=self.options.max_output_tokens, max_attempts=1)
            if not isinstance(result, dict):
                raise ValueError("模型必须返回 JSON 对象")
            record["outcome"] = "received"
            if time.monotonic() - self.started > self.options.total_timeout:
                raise PipelineError("TIME_BUDGET", "模型响应超过本次总时限")
            return result
        except PipelineError:
            raise
        except ValueError:
            record["outcome"] = "invalid_response"
            raise
        except Exception as exc:
            record["outcome"] = "provider_error"
            record["error_type"] = type(exc).__name__
            # 不记录异常正文，服务商可能把问卷或鉴权信息回显其中。
            raise PipelineError("MODEL_REQUEST_FAILED", "模型请求失败，请检查服务配置或稍后重试") from exc
        finally:
            record["elapsed_seconds"] = round(time.monotonic() - start, 3)
