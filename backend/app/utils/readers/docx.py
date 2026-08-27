"""读取 DOCX 包内正文、表格和附属文字；不执行宏、域代码或外部链接。"""
from zipfile import ZipFile

from .base import DocumentReader, DocumentBuilder, check_archive, parse_xml

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def visible_text(node):
    parts = []
    for el in node.iter():
        if el.tag == W + "t":
            parts.append(el.text or "")
        elif el.tag == W + "tab":
            parts.append("\t")
        elif el.tag in {W + "br", W + "cr"}:
            parts.append("\n")
    return "".join(parts)


class DocxReader(DocumentReader):
    def read(self, path, *, file_index, limits):
        check_archive(path, limits)
        builder = DocumentBuilder(path, "docx", file_index, limits)
        table_index = paragraph_index = cell_count = 0
        with ZipFile(path) as archive:
            parts = ["word/document.xml"] + sorted(name for name in archive.namelist() if
                name.startswith(("word/header", "word/footer", "word/footnotes", "word/endnotes", "word/comments")) and name.endswith(".xml"))
            for part in parts:
                root = parse_xml(archive.read(part))
                container = root.find(W + "body") if part == "word/document.xml" else root
                if container is None:
                    continue
                # 正文/附属内容保留顺序；单元格中的段落由表格读取，避免重复。
                def walk(parent):
                    for child in parent:
                        if child.tag in {W + "p", W + "tbl"}:
                            yield child
                        else:
                            yield from walk(child)

                for node in walk(container):
                    if node.tag == W + "p":
                        text = visible_text(node)
                        sid = builder.source("paragraph", {"index": paragraph_index, "part": part}, text)
                        paragraph_index += 1
                        if text.strip():
                            style = node.find(".//" + W + "pStyle")
                            heading = style is not None and "heading" in style.get(W + "val", "").lower()
                            builder.block("heading" if heading else "paragraph", text=text, source_refs=[sid])
                    else:
                        for r, row in enumerate(node.findall(W + "tr")):
                            values, refs = [], []
                            for c, cell in enumerate(row.findall(W + "tc")):
                                cell_count += 1
                                if cell_count > limits.max_cells:
                                    from .base import DocumentReadError
                                    raise DocumentReadError("CELL_LIMIT", "Word 表格超过单元格限额")
                                text = "\n".join(visible_text(p) for p in cell.iter(W + "p"))
                                sid = builder.source("table", {"table_index": table_index, "row": r, "col": c, "part": part}, text,
                                    cell_properties=[el.tag.rsplit("}", 1)[-1] + ":" + str(el.attrib) for el in cell.findall("./" + W + "tcPr/*")])
                                values.append(text)
                                refs.append(sid)
                                if cell.find(".//" + W + "tbl") is not None:
                                    builder.warning("NESTED_DOCX_TABLE", "单元格包含嵌套表格，需核对", source_refs=[sid])
                            if values:
                                builder.block("table", rows=[values], cell_sources=[refs], source_refs=refs)
                        table_index += 1
                    for image_index, image in enumerate(el for el in node.iter() if el.tag.rsplit("}", 1)[-1] in {"blip", "imagedata"}):
                        sid = builder.source("image", {"status": "unrecognized", "part": part, "block_index": len(builder.doc.blocks), "image_index": image_index}, relationship=str(image.attrib))
                        builder.block("image", source_refs=[sid], image_status="unrecognized")
                        builder.warning("UNRECOGNIZED_IMAGE", "Word 内嵌图片尚未识别", source_refs=[sid])
                if any(el.tag.rsplit("}", 1)[-1] in {"altChunk", "object", "oMath", "fldSimple", "instrText", "del", "ins"} for el in root.iter()):
                    builder.warning("DOCX_SPECIAL_CONTENT", "文档含域、修订或其他复杂内容，需要核对")
        return builder.finish()
