"""纯文本与 HTML 只读解析；绝不执行脚本或获取外部资源。"""
from html.parser import HTMLParser
import re

from .base import DocumentReader, DocumentBuilder


def decode_text(data: bytes, builder) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            return data.decode("utf-16")
        from charset_normalizer import from_bytes
        result = from_bytes(data).best()
        if result is not None:
            builder.warning("ENCODING_DETECTED", f"使用自动识别的编码 {result.encoding}，请核对文字")
            return str(result)
        builder.warning("TEXT_DECODE_REPLACED", "无法可靠识别编码，部分字符已替换", severity="error")
        return data.decode("utf-8", errors="replace")


class TextReader(DocumentReader):
    def read(self, path, *, file_index, limits):
        suffix = path.suffix.lower()
        format = "html" if suffix in {".html", ".htm"} else "md" if suffix in {".md", ".markdown"} else "txt"
        builder = DocumentBuilder(path, format, file_index, limits)
        text = decode_text(path.read_bytes(), builder)
        if format == "html":
            parser = _SafeHTML(text, builder)
            parser.feed(text)
            parser.close()
            parser.finish()
        else:
            for line_no, line in enumerate(text.splitlines(), 1):
                if line.strip():
                    sid = builder.source("line", {"line": line_no}, line)
                    builder.block("heading" if format == "md" and line.lstrip().startswith("#") else "paragraph", text=line, source_refs=[sid])
                    if format == "md" and re.search(r"!\[[^\]]*\](?:\(|\[)|<img\b", line, re.I):
                        image_sid = builder.source("image", {"status": "unrecognized", "line": line_no})
                        builder.block("image", source_refs=[image_sid], image_status="unrecognized")
                        builder.warning("UNRECOGNIZED_IMAGE", "Markdown 图片尚未识别，未访问链接", source_refs=[image_sid])
        return builder.finish()


class _SafeHTML(HTMLParser):
    """保留文本顺序和表格逐格定位，脚本/样式不进入内容。"""
    def __init__(self, raw, builder):
        super().__init__(convert_charrefs=True)
        self.raw, self.builder = raw, builder
        self.offsets = [0]
        for line in raw.splitlines(keepends=True):
            self.offsets.append(self.offsets[-1] + len(line))
        self.skip = 0
        self.buffer, self.start = [], 0
        self.heading = False
        self.table_depth = 0
        self.table_index = -1
        self.row_index = 0
        self.row, self.refs = [], []
        self.cell = None

    def pos(self):
        line, col = self.getpos()
        return self.offsets[min(line - 1, len(self.offsets) - 1)] + col

    def flush(self, end=None):
        text = "".join(self.buffer).strip()
        if text:
            end = self.pos() if end is None else end
            sid = self.builder.source("char_range", {"char_range": [self.start, max(self.start, end - 1)]}, self.raw[self.start:end])
            self.builder.block("heading" if self.heading else "paragraph", text=text, source_refs=[sid])
        self.buffer = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.skip += 1
        if self.skip:
            return
        if tag == "table":
            self.flush()
            self.table_depth += 1
            self.table_index += 1
            if self.table_depth > 1:
                self.builder.warning("NESTED_HTML_TABLE", "嵌套表格需要核对结构")
        elif tag == "tr":
            self.emit_row()
        elif tag in {"td", "th"}:
            self.flush()
            self.cell = self.pos()
        elif tag in {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6"}:
            if self.cell is None:
                self.flush()
                self.heading = tag.startswith("h")
        elif tag == "img":
            if self.cell is None:
                self.flush()
            sid = self.builder.source("image", {"status": "unrecognized", "char_range": [self.pos(), self.pos() + len(self.get_starttag_text()) - 1]})
            self.builder.block("image", source_refs=[sid], image_status="unrecognized")
            self.builder.warning("UNRECOGNIZED_IMAGE", "HTML 图片未读取，未请求外部地址", source_refs=[sid])
        elif tag == "br":
            self.buffer.append("\n")

    def handle_data(self, data):
        if self.skip:
            return
        if not self.buffer:
            self.start = self.pos()
        self.buffer.append(data)

    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self.skip:
            self.skip -= 1
            return
        if self.skip:
            return
        if tag in {"td", "th"} and self.cell is not None:
            end = self.pos() + len(tag) + 3
            sid = self.builder.source("char_range", {"char_range": [self.cell, end - 1]}, self.raw[self.cell:end], table_index=self.table_index, row=self.row_index, col=len(self.row))
            self.row.append("".join(self.buffer).strip())
            self.refs.append(sid)
            self.buffer, self.cell = [], None
        elif tag == "tr":
            self.emit_row()
        elif tag == "table":
            self.emit_row()
            self.table_depth = max(0, self.table_depth - 1)
        elif tag in {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6"} and self.cell is None:
            self.flush()
            self.heading = False

    def emit_row(self):
        if self.row:
            self.builder.block("table", rows=[self.row], cell_sources=[self.refs], source_refs=self.refs)
            self.row, self.refs = [], []
            self.row_index += 1

    def finish(self):
        if self.cell is not None or self.table_depth:
            self.builder.warning("MALFORMED_HTML", "HTML 表格未闭合，需核对内容完整性")
        self.flush(len(self.raw))
        self.emit_row()
