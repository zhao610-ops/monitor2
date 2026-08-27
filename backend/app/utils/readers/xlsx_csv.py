"""任意表名/列布局的表格读取；不解释题型，不执行公式。"""
import csv
import io
from zipfile import ZipFile
import posixpath

from .base import DocumentReader, DocumentBuilder, DocumentReadError, check_archive, parse_xml
from .text_html_md import decode_text


class SpreadsheetReader(DocumentReader):
    def read(self, path, *, file_index, limits):
        builder = DocumentBuilder(path, path.suffix[1:].lower(), file_index, limits)
        if path.suffix.lower() == ".csv":
            self._csv(path, builder)
        else:
            self._xlsx(path, builder)
        return builder.finish()

    def _csv(self, path, builder):
        text = decode_text(path.read_bytes(), builder)
        try:
            dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        reader = csv.reader(io.StringIO(text, newline=""), dialect, strict=True)
        count = 0
        previous_line = 0
        for row_index, row in enumerate(reader):
            count += len(row)
            if count > builder.limits.max_cells:
                raise DocumentReadError("CELL_LIMIT", "CSV 单元格数量超过限额")
            refs = [builder.source("table", {"table_index": 0, "row": row_index, "col": col, "line": previous_line + 1}, value, end_line=reader.line_num) for col, value in enumerate(row)]
            previous_line = reader.line_num
            if row:
                builder.block("table", rows=[row], cell_sources=[refs], source_refs=refs)

    def _xlsx(self, path, builder):
        import openpyxl
        check_archive(path, builder.limits)
        merges = {}
        with ZipFile(path) as archive:
            ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
            rel_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
            relationships = {r.get("Id"): r.get("Target") for r in parse_xml(archive.read("xl/_rels/workbook.xml.rels")) if r.get("TargetMode") != "External"}
            for sheet in parse_xml(archive.read("xl/workbook.xml")).iter(ns + "sheet"):
                target = relationships.get(sheet.get(rel_ns + "id"), "")
                part = target.lstrip("/") if target.startswith("/") else posixpath.normpath("xl/" + target)
                if part in archive.namelist():
                    merges[sheet.get("name")] = [m.get("ref") for m in parse_xml(archive.read(part)).iter(ns + "mergeCell")]
        # 只读模式避免格式化到整列的工作簿在加载时分配大量单元格。
        wb = openpyxl.load_workbook(path, read_only=True, data_only=False, keep_links=False)
        try:
            builder.doc.sheet_names = wb.sheetnames
            total = 0
            for ws in wb.worksheets:
                rows, cols = ws.max_row or 0, ws.max_column or 0
                total += rows * cols
                if total > builder.limits.max_cells:
                    raise DocumentReadError("CELL_LIMIT", "工作表范围超过单元格限额")
                if ws.sheet_state != "visible":
                    builder.warning("HIDDEN_SHEET", f"已保留隐藏工作表：{ws.title}", severity="info")
                merged_ranges = [(ref, openpyxl.utils.range_boundaries(ref)) for ref in merges.get(ws.title, [])]
                if len(merged_ranges) * rows * cols > 20000000:
                    raise DocumentReadError("MERGE_LIMIT", "合并单元格复杂度超过限额")
                for r, row in enumerate(ws.iter_rows(), 1):
                    values, refs = [], []
                    for c, cell in enumerate(row, 1):
                        value = "" if cell.value is None else str(cell.value)
                        merge = next((ref for ref, (c1, r1, c2, r2) in merged_ranges if c1 <= c <= c2 and r1 <= r <= r2), None)
                        sid = builder.source("cell", {"sheet": ws.title, "cell": f"{openpyxl.utils.get_column_letter(c)}{r}"}, value,
                            **({"merged_range": merge, "merged_anchor": merge.split(":")[0]} if merge else {}))
                        values.append(value)
                        refs.append(sid)
                        if cell.data_type == "f":
                            builder.warning("FORMULA_UNEVALUATED", "保留了公式原文，未计算其结果", source_refs=[sid])
                    if values:
                        builder.block("table", rows=[values], cell_sources=[refs], source_refs=refs)
            with ZipFile(path) as archive:
                for name in archive.namelist():
                    if name.startswith("xl/media/") and not name.endswith("/"):
                        sid = builder.source("image", {"status": "unrecognized", "part": name})
                        builder.block("image", source_refs=[sid], image_status="unrecognized")
                        builder.warning("UNRECOGNIZED_IMAGE", "工作簿含尚未识别的图片", source_refs=[sid])
        finally:
            wb.close()
