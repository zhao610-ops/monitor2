"""只读文件适配器的公共约束：限额、稳定编号、来源与告警。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZipFile, BadZipFile
from xml.etree import ElementTree

from app.utils.document_model import Document, DocumentBlock, SourceEntry

READER_VERSION = "0.2.0"


class DocumentReadError(ValueError):
    """可向调用方展示的读取失败；不返回伪造的成功文档。"""
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def parse_xml(data: bytes):
    """禁止 DTD/实体声明；只解析已受展开大小限制的包内 XML。"""
    upper = data.replace(b"\x00", b"").upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        raise DocumentReadError("UNSAFE_XML", "文档包含不支持的 XML 实体声明")
    return ElementTree.fromstring(data)


@dataclass(frozen=True)
class ReaderLimits:
    max_file_bytes: int = 50 * 1024 * 1024
    max_expanded_bytes: int = 100 * 1024 * 1024
    max_archive_entries: int = 10000
    max_files: int = 10
    max_pages: int = 300
    max_cells: int = 200000
    max_sources: int = 250000
    max_text_chars: int = 2000000


def check_archive(path: Path, limits: ReaderLimits) -> None:
    """仅检查目录，不解压到磁盘，也不跟随包内链接。"""
    try:
        with ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > limits.max_archive_entries or sum(i.file_size for i in entries) > limits.max_expanded_bytes:
                raise DocumentReadError("ARCHIVE_LIMIT", "压缩文档展开后超过读取限额")
            if any(i.flag_bits & 1 for i in entries):
                raise DocumentReadError("ENCRYPTED_DOCUMENT", "暂不支持加密文档")
    except BadZipFile as exc:
        raise DocumentReadError("INVALID_ARCHIVE", "文档不是有效的 Office 文件") from exc


class DocumentReader(ABC):
    @abstractmethod
    def read(self, path: Path, *, file_index: int, limits: ReaderLimits) -> Document:
        """读取单个文件，不调用模型、不修改输入。"""


class DocumentBuilder:
    def __init__(self, path: Path, format: str, file_index: int, limits: ReaderLimits):
        self.doc = Document(doc_id=f"f{file_index}", file_name=path.name, format=format)
        self.file_index = file_index
        self.limits = limits
        self.chars = 0

    def source(self, kind: str, location: dict, text: str = "", **meta) -> str:
        self.chars += len(text)
        if len(self.doc.registry) >= self.limits.max_sources or self.chars > self.limits.max_text_chars:
            raise DocumentReadError("CONTENT_LIMIT", "文档内容超过读取限额，不返回截断结果")
        sid = f"f{self.file_index}.{kind}.{len(self.doc.registry) + 1:06d}"
        self.doc.registry[sid] = SourceEntry(
            source_id=sid, file_index=self.file_index, file_name=self.doc.file_name,
            kind=kind, location=location, raw_text=text, meta=meta,
        )
        return sid

    def block(self, kind: str, **kwargs) -> None:
        self.doc.blocks.append(DocumentBlock(block_id=f"f{self.file_index}.block.{len(self.doc.blocks) + 1:06d}", kind=kind, **kwargs))

    def warning(self, code: str, message: str, *, source_refs=None, severity="warning") -> None:
        self.doc.warnings.append({"code": code, "severity": severity, "message": message, "source_refs": source_refs or []})

    def finish(self) -> Document:
        if not any(e.raw_text.strip() for e in self.doc.registry.values()):
            self.warning("EMPTY_DOCUMENT", "没有读取到可用文字，不能判定问卷完整", severity="error")
        return self.doc
