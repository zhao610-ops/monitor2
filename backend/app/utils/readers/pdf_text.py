"""文字型 PDF 按物理页和区域读取；扫描页/图片只登记，不假装 OCR 成功。"""
from .base import DocumentReader, DocumentBuilder, DocumentReadError


class PdfTextReader(DocumentReader):
    def read(self, path, *, file_index, limits):
        import fitz
        builder = DocumentBuilder(path, "pdf_text", file_index, limits)
        with fitz.open(path) as pdf:
            if pdf.needs_pass:
                raise DocumentReadError("ENCRYPTED_DOCUMENT", "暂不支持加密 PDF")
            if len(pdf) > limits.max_pages:
                raise DocumentReadError("PAGE_LIMIT", "PDF 页数超过限额")
            builder.doc.page_count = len(pdf)
            for page_no, page in enumerate(pdf, 1):
                has_text = False
                for block in page.get_text("blocks", sort=True):
                    if len(block) > 6 and block[6] != 0:
                        continue
                    text = block[4]
                    if not text.strip():
                        continue
                    has_text = True
                    sid = builder.source("rect", {"page": page_no, "bbox": list(block[:4]), "unit": "pt"}, text,
                        page_label=page.get_label(), rotation=page.rotation)
                    builder.block("paragraph", text=text, source_refs=[sid])
                for info in page.get_image_info():
                    sid = builder.source("image", {"page": page_no, "bbox": list(info["bbox"]), "unit": "pt", "status": "unrecognized"})
                    builder.block("image", source_refs=[sid], image_status="unrecognized")
                    builder.warning("UNRECOGNIZED_IMAGE", f"第 {page_no} 页含尚未识别的图片", source_refs=[sid])
                if not has_text:
                    sid = builder.source("page", {"page": page_no})
                    builder.warning("PAGE_WITHOUT_TEXT", f"第 {page_no} 页没有可提取文字，可能是扫描页或空白页", source_refs=[sid])
        return builder.finish()
