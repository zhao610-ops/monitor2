"""市场上下文数据结构（第一步：仅结构定义，构建器在第三步实现）。

关键命名约定（见设计文档修订 #5）：
- source_type 表示信息来源类别（provided / inferred / assumption），
  不是置信度；置信度用可选的 confidence 字段单独表达。
- 推断条目若通过编号互相引用，使用稳定的 item_id。
- feature_tested（问卷测试某功能）≠ feature_exists（产品已具备该功能）；
  painpoint_listed（问卷列出某痛点）≠ painpoint_prevalent（消费者普遍存在该痛点）。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ContextItem(_Base):
    item_id: str = ""  # 稳定编号，供推断条目互相引用（basis 中可用 "inferred:<item_id>"）
    content: str = ""
    basis: list[str] = Field(default_factory=list)  # source_refs 或 "inferred:<item_id>"
    source_type: str = "provided"  # provided | inferred | assumption（来源类别）
    nature: str = ""  # feature_tested / feature_exists / painpoint_listed / painpoint_prevalent / ...
    confidence: float | None = None  # 可选置信度，独立于 source_type
    pending: bool = False  # 待确认


class SimulationAssumption(_Base):
    name: str = ""
    value: Any = None  # 具体参数值
    scope: str = ""  # 适用范围（哪些 Agent / 阶段）
    seed: int | None = None  # 随机种子
    rule_version: str = ""  # 生成规则版本


class MarketContext(_Base):
    provided: list[ContextItem] = Field(default_factory=list)
    inferred: list[ContextItem] = Field(default_factory=list)
    assumptions: list[SimulationAssumption] = Field(default_factory=list)
    draft: bool = False  # 整体校验为 confirm/block 时置真，不作为可运行结果交付
