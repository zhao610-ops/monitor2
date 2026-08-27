"""多格式问卷只读入口；与旧 FileParser 并存，不接入现有上传接口。"""
from pathlib import Path

from app.utils.document_model import Document, DocumentBundle
from .base import DocumentReadError, ReaderLimits, READER_VERSION

SUPPORTED_EXTENSIONS = frozenset({".xlsx", ".csv", ".docx", ".pdf", ".txt", ".md", ".markdown", ".html", ".htm"})


def read_document(path: str | Path, *, file_index: int = 1, limits: ReaderLimits | None = None) -> Document:
    limits = limits or ReaderLimits()
    path = Path(path)
    if file_index < 1:
        raise ValueError("文件编号从 1 开始")
    if not path.is_file():
        raise DocumentReadError("FILE_NOT_FOUND", "输入文件不存在或不是普通文件")
    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise DocumentReadError("UNSUPPORTED_FORMAT", f"暂不支持 {path.suffix}，请转换为支持的问卷格式")
    if path.stat().st_size > limits.max_file_bytes:
        raise DocumentReadError("FILE_LIMIT", "文件超过大小限额")
    from .xlsx_csv import SpreadsheetReader
    from .docx import DocxReader
    from .pdf_text import PdfTextReader
    from .text_html_md import TextReader
    reader = {".xlsx": SpreadsheetReader, ".csv": SpreadsheetReader, ".docx": DocxReader, ".pdf": PdfTextReader}.get(path.suffix.lower(), TextReader)()
    try:
        return reader.read(path, file_index=file_index, limits=limits)
    except DocumentReadError:
        raise
    except Exception as exc:
        raise DocumentReadError("READ_FAILED", f"无法读取 {path.name}，请检查文件是否损坏或加密") from exc


def read_documents(paths: list[str | Path], *, limits: ReaderLimits | None = None) -> DocumentBundle:
    limits = limits or ReaderLimits()
    if not paths or len(paths) > limits.max_files:
        raise DocumentReadError("FILE_COUNT", f"请提供 1 至 {limits.max_files} 个文件")
    documents = [read_document(p, file_index=i, limits=limits) for i, p in enumerate(paths, 1)]
    if sum(len(d.registry) for d in documents) > limits.max_sources or sum(len(e.raw_text) for d in documents for e in d.registry.values()) > limits.max_text_chars:
        raise DocumentReadError("BUNDLE_LIMIT", "多文件合计超过内容限额")
    bundle = DocumentBundle.from_documents(documents)
    if bundle.check_references():
        raise DocumentReadError("SOURCE_INTEGRITY", "读取结果存在无法定位的来源")
    return bundle
