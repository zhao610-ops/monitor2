"""第一步：多格式文档中间表示与来源注册表。

定义：
- SourceEntry：一个可溯源的最小内容单元（单元格 / 段落 / 区域 / 图片 …）。
- DocumentBlock：文档内的结构块（标题 / 段落 / 表格 / 图片）。
- Document：单个文件的结构化表示 + 该文件的来源注册表。
- DocumentBundle：多文件合并结果 + 全局来源注册表。

本层不解析任何具体文件格式（那是第二步 reader 的职责），只定义数据结构、
合并时的来源编号去重，以及位置类型约定。

位置类型（kind）与 location 约定：
- cell       {"sheet": "...", "cell": "B4"}            Excel 单元格
- table      {"table_index": i, "row": r, "col": c}    Word 表格单元格（多形态，不强制字段）
- page       {"page": n}                               物理页序号（从 1 起）
- rect       {"page": n, "bbox": [x0,y0,x1,y1], "unit": "pt"}
- paragraph  {"index": n}                              Word 段落索引（从 0 起）
- image      {"pixel_bbox": [...], "width": w, "height": h, "status": "unrecognized"}
- line       {"line": n}                               TXT/MD/HTML 行号（从 1 起）
- char_range {"char_range": [start, end]}              TXT/MD/HTML 字符区间（闭区间）
"""

from __future__ import annotations

from typing import Any
from copy import deepcopy
import math

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _Base(BaseModel):
    # 拒绝未知字段：防止拼写错误被静默丢弃（丢信息）。
    model_config = ConfigDict(extra="forbid")


# 各 kind 的位置必备字段（"table" 为多形态，不做强制）。
LOCATION_REQUIRED_KEYS: dict[str, tuple[str, ...]] = {
    "cell": ("sheet", "cell"),
    "line": ("line",),
    "char_range": ("char_range",),
    "page": ("page",),
    "rect": ("page", "bbox"),
    "paragraph": ("index",),
    "image": ("status",),
}

SOURCE_KINDS: tuple[str, ...] = tuple(LOCATION_REQUIRED_KEYS) + ("table",)


def validate_location(kind: str, location: dict[str, Any]) -> list[str]:
    """校验位置约定；未知类型必须显式报告，不能默认为可追溯。"""
    if kind not in SOURCE_KINDS:
        return [f"未知位置类型 {kind}"]
    required = LOCATION_REQUIRED_KEYS.get(kind)
    problems = [f"{kind} 位置缺少字段 {k}" for k in required or () if k not in location]
    for name, minimum in (("page", 1), ("line", 1), ("index", 0), ("table_index", 0), ("row", 0), ("col", 0)):
        if name in location and (type(location[name]) is not int or location[name] < minimum):
            problems.append(f"{name} 必须是不小于 {minimum} 的整数")
    if kind == "cell" and (not location.get("sheet") or not location.get("cell")):
        problems.append("单元格位置不能为空")
    if kind == "table" and not (
        all(k in location for k in ("table_index", "row", "col"))
        or all(k in location for k in ("sheet", "range"))
        or "line" in location
    ):
        problems.append("表格位置必须带表索引和行列、工作表范围或原始行号")
    for key, size in (("bbox", 4), ("pixel_bbox", 4), ("char_range", 2)):
        if key not in location:
            continue
        values = location[key]
        if not isinstance(values, list) or len(values) != size or not all(
            type(v) in (int, float) and math.isfinite(v) for v in values
        ):
            problems.append(f"{key} 格式无效")
        elif (size == 2 and (values[0] < 0 or values[1] < values[0])) or (
            size == 4 and (values[2] < values[0] or values[3] < values[1])
        ):
            problems.append(f"{key} 范围无效")
    if kind == "rect" and location.get("unit") != "pt":
        problems.append("PDF 区域单位必须为 pt")
    if kind == "image" and location.get("status") not in {"unrecognized", "ocr_text"}:
        problems.append("图片识别状态无效")
    if kind == "char_range" and isinstance(location.get("char_range"), list) and any(type(v) is not int for v in location["char_range"]):
        problems.append("字符区间必须使用整数索引")
    return problems


class SourceEntry(_Base):
    source_id: str = Field(min_length=1)
    file_index: int = Field(ge=1)
    file_name: str
    kind: str
    location: dict[str, Any] = Field(default_factory=dict)
    raw_text: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)


class DocumentBlock(_Base):
    block_id: str
    kind: str  # "heading" | "paragraph" | "table" | "image"
    text: str | None = None
    source_refs: list[str] = Field(default_factory=list)
    # 表格专用：cells 与来源逐格对应，必须同形。
    rows: list[list[str]] | None = None
    cell_sources: list[list[str]] | None = None
    # 图片
    image_status: str | None = None
    ocr_text: str | None = None

    @model_validator(mode="after")
    def _check_cell_sources_shape(self) -> "DocumentBlock":
        has_rows = self.rows is not None
        has_sources = self.cell_sources is not None
        if has_rows != has_sources:
            raise ValueError("表格块 rows 与 cell_sources 必须同时提供")
        if has_rows and has_sources:
            if len(self.rows) != len(self.cell_sources):
                raise ValueError("rows 与 cell_sources 行数不一致")
            for r, cs in zip(self.rows, self.cell_sources):
                if len(r) != len(cs):
                    raise ValueError("rows 与 cell_sources 某行列数不一致")
        return self


class Document(_Base):
    doc_id: str
    file_name: str
    format: str  # "xlsx"|"csv"|"docx"|"pdf_text"|"txt"|"md"|"html"
    blocks: list[DocumentBlock] = Field(default_factory=list)
    registry: dict[str, SourceEntry] = Field(default_factory=dict)
    page_count: int | None = None
    sheet_names: list[str] | None = None
    warnings: list[dict[str, Any]] = Field(default_factory=list)


class DocumentBundle(_Base):
    documents: list[Document] = Field(default_factory=list)
    registry: dict[str, SourceEntry] = Field(default_factory=dict)
    warnings: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_consistency(self) -> "DocumentBundle":
        """构造、反序列化统一校验；注册表不能成为两份不一致的事实来源。"""
        expected = self._merge_registry(self.documents)
        if self.registry != expected:
            raise ValueError("bundle 注册表与文档注册表不一致")
        return self

    @staticmethod
    def _merge_registry(documents: list[Document]) -> dict[str, SourceEntry]:
        registry: dict[str, SourceEntry] = {}
        doc_ids: set[str] = set()
        for doc in documents:
            if doc.doc_id in doc_ids:
                raise ValueError(f"重复文档编号: {doc.doc_id}")
            doc_ids.add(doc.doc_id)
            for sid, entry in doc.registry.items():
                if sid != entry.source_id:
                    raise ValueError(f"注册表键与 source_id 不一致: {sid}")
                if sid in registry:
                    raise ValueError(f"重复 source_id: {sid!r}")
                if entry.file_name != doc.file_name:
                    raise ValueError(f"来源所属文件不一致: {sid}")
                registry[sid] = entry
        return registry

    @classmethod
    def from_documents(cls, documents: list[Document]) -> "DocumentBundle":
        """合并多个 Document 为 bundle。

        - 重复 source_id 直接报错（不静默覆盖）。
        - 位置类型缺失的条目记入 warnings（不报错）。
        """
        registry = cls._merge_registry(documents)
        warnings: list[dict[str, Any]] = []
        for doc in documents:
            warnings.extend({**deepcopy(w), "doc_id": doc.doc_id, "file_name": doc.file_name} for w in doc.warnings)
            for entry in doc.registry.values():
                for problem in validate_location(entry.kind, entry.location):
                    warnings.append(
                        {"code": "INVALID_LOCATION", "severity": "error", "source_refs": [entry.source_id], "message": problem}
                    )
        return cls(documents=documents, registry=registry, warnings=warnings)

    def check_references(self) -> list[dict[str, str]]:
        """核对所有块引用到的 source_id 是否都在合并注册表中；返回缺失清单。"""
        missing: list[dict[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for doc in self.documents:
            for block in doc.blocks:
                refs = list(block.source_refs)
                if block.cell_sources:
                    for row in block.cell_sources:
                        refs.extend(row)
                for ref in refs:
                    if ref not in self.registry:
                        key = (doc.doc_id, ref)
                        if key not in seen:
                            seen.add(key)
                            missing.append({"doc_id": doc.doc_id, "source_id": ref})
        return missing


def build_document_index(bundle: DocumentBundle) -> dict[str, Any]:
    """生成可持久化的原始索引；第三步可追加章节计划，不删改来源。"""
    checked = DocumentBundle.model_validate(bundle.model_dump(mode="json"))
    return {"schema_version": "2.0", **checked.model_dump(mode="json")}
