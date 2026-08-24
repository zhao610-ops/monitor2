"""生成包含完整统计、全部图表、正文和附录的报告 PDF。"""

from __future__ import annotations

import html
import json
import math
import os
import re
from typing import Any, Dict, Iterable, List

from reportlab.graphics.charts.piecharts import Pie
from reportlab.graphics.shapes import Circle, Drawing, Line, Polygon, PolyLine, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    KeepTogether,
    LongTable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.platypus.tableofcontents import TableOfContents

from ..config import Config
from ..utils.logger import get_logger
from .report_analytics import ReportAnalyticsService


logger = get_logger("mirofish.report_pdf")

PAGE_WIDTH, PAGE_HEIGHT = A4
CONTENT_WIDTH = PAGE_WIDTH - 36 * mm
PRIMARY = colors.HexColor("#243B53")
NAVY = colors.HexColor("#102A43")
SLATE = colors.HexColor("#486581")
ACCENT = colors.HexColor("#2563EB")
ACCENT_ALT = colors.HexColor("#10B981")
CORAL = colors.HexColor("#F36F56")
YELLOW = colors.HexColor("#F6C344")
MUTED = colors.HexColor("#64748B")
LIGHT = colors.HexColor("#F1F5F9")
BORDER = colors.HexColor("#CBD5E1")
NEGATIVE = colors.HexColor("#EF4444")


class ConsultingDocTemplate(SimpleDocTemplate):
    """为咨询报告目录收集一级章节并创建 PDF 书签。"""

    def afterFlowable(self, flowable: Any) -> None:
        if not isinstance(flowable, Paragraph):
            return
        if flowable.style.name != "SectionTitle":
            return
        title = flowable.getPlainText()
        key = f"section-{self.seq.nextf('section')}"
        self.canv.bookmarkPage(key)
        self.canv.addOutlineEntry(title, key, level=0, closed=False)
        self.notify("TOCEntry", (0, title, self.page, key))


def _read_json(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as stream:
        data = json.load(stream)
    if not isinstance(data, dict):
        raise ValueError(f"JSON 文件格式错误: {path}")
    return data


def _register_font() -> tuple[str, str]:
    """优先嵌入微软雅黑，并提供可移植的中文字体后备方案。"""
    configured = os.environ.get("REPORT_PDF_FONT_PATH", "").strip()
    candidates = [
        (configured, "微软雅黑"),
        (os.path.join(os.path.dirname(__file__), "../assets/fonts/msyh.ttf"), "微软雅黑"),
        ("/app/backend/app/assets/fonts/msyh.ttf", "微软雅黑"),
        ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", "微软雅黑兼容字体"),
        ("/System/Library/Fonts/STHeiti Medium.ttc", "微软雅黑兼容字体"),
        ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", "微软雅黑兼容字体"),
    ]
    for font_path, font_label in candidates:
        if font_path and os.path.isfile(font_path):
            try:
                pdfmetrics.registerFont(TTFont("MicrosoftYaHei", font_path))
                return "MicrosoftYaHei", font_label
            except Exception as error:
                logger.warning("加载 PDF 中文字体失败: path=%s, error=%s", font_path, error)

    raise RuntimeError(
        "未找到可嵌入的中文字体。请设置 REPORT_PDF_FONT_PATH 指向已授权的微软雅黑字体文件"
    )


def _metric_value(value: Any, suffix: str = "") -> str:
    if value is None:
        return "-"
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return f"{value}{suffix}"


def _empty_chart(font_name: str, message: str = "暂无有效数据") -> Drawing:
    drawing = Drawing(500, 150)
    drawing.add(Rect(0, 0, 500, 150, fillColor=colors.white, strokeColor=BORDER))
    drawing.add(String(250, 72, message, textAnchor="middle", fontName=font_name, fontSize=10, fillColor=MUTED))
    return drawing


def _line_chart(data: List[Dict[str, Any]], font_name: str) -> Drawing:
    if not data:
        return _empty_chart(font_name)
    drawing = Drawing(500, 205)
    left, bottom, width, height = 48, 35, 425, 140
    max_value = max(max(item.get("twitter_actions", 0), item.get("reddit_actions", 0)) for item in data) or 1
    drawing.add(Line(left, bottom, left, bottom + height, strokeColor=BORDER))
    drawing.add(Line(left, bottom, left + width, bottom, strokeColor=BORDER))

    for index in range(5):
        value = max_value * index / 4
        y = bottom + height * index / 4
        drawing.add(Line(left, y, left + width, y, strokeColor=colors.HexColor("#E2E8F0"), strokeWidth=0.5))
        drawing.add(String(left - 7, y - 3, str(round(value)), textAnchor="end", fontName=font_name, fontSize=7, fillColor=MUTED))

    def points_for(key: str) -> List[float]:
        points: List[float] = []
        denominator = max(len(data) - 1, 1)
        for index, item in enumerate(data):
            x = left + width * index / denominator
            y = bottom + height * float(item.get(key, 0)) / max_value
            points.extend([x, y])
        return points

    twitter_points = points_for("twitter_actions")
    reddit_points = points_for("reddit_actions")
    drawing.add(PolyLine(twitter_points, strokeColor=ACCENT, strokeWidth=2))
    drawing.add(PolyLine(reddit_points, strokeColor=ACCENT_ALT, strokeWidth=2))

    label_indices = sorted({0, len(data) - 1, *[round((len(data) - 1) * i / 4) for i in range(1, 4)]})
    for index in label_indices:
        item = data[index]
        x = left + width * index / max(len(data) - 1, 1)
        drawing.add(String(x, bottom - 14, f"R{item.get('round_num', 0)}", textAnchor="middle", fontName=font_name, fontSize=7, fillColor=MUTED))

    drawing.add(Rect(330, 187, 10, 4, fillColor=ACCENT, strokeColor=ACCENT))
    drawing.add(String(345, 184, "Plaza", fontName=font_name, fontSize=8, fillColor=PRIMARY))
    drawing.add(Rect(400, 187, 10, 4, fillColor=ACCENT_ALT, strokeColor=ACCENT_ALT))
    drawing.add(String(415, 184, "Community", fontName=font_name, fontSize=8, fillColor=PRIMARY))
    return drawing


def _pie_chart(data: List[Dict[str, Any]], font_name: str) -> Drawing:
    values = [float(item.get("value", 0)) for item in data]
    if not data or not any(values):
        return _empty_chart(font_name)
    drawing = Drawing(500, 190)
    pie = Pie()
    pie.x = 45
    pie.y = 20
    pie.width = 150
    pie.height = 150
    pie.data = values
    pie.labels = [f"{item.get('label')}: {int(item.get('value', 0))}" for item in data]
    pie.slices[0].fillColor = ACCENT
    if len(data) > 1:
        pie.slices[1].fillColor = ACCENT_ALT
    pie.slices.strokeColor = colors.white
    pie.slices.strokeWidth = 1
    pie.simpleLabels = 0
    pie.sideLabels = 1
    pie.slices.fontName = font_name
    pie.slices.fontSize = 8
    drawing.add(pie)

    total = sum(values)
    for index, item in enumerate(data):
        y = 120 - index * 38
        color = ACCENT if index == 0 else ACCENT_ALT
        drawing.add(Rect(300, y, 14, 14, fillColor=color, strokeColor=color))
        percent = item.get("value", 0) / total * 100 if total else 0
        drawing.add(String(325, y + 2, f"{item.get('label')}  {item.get('value', 0)} ({percent:.1f}%)", fontName=font_name, fontSize=9, fillColor=PRIMARY))
    return drawing


def _horizontal_bars(
    data: List[Dict[str, Any]],
    font_name: str,
    label_key: str,
    value_key: str,
    limit: int = 10,
    color: colors.Color = ACCENT,
) -> Drawing:
    rows = data[:limit]
    if not rows:
        return _empty_chart(font_name)
    height = max(160, 34 + len(rows) * 22)
    drawing = Drawing(500, height)
    left, bar_left, width = 8, 155, 300
    max_value = max(float(item.get(value_key, 0)) for item in rows) or 1
    for index, item in enumerate(rows):
        y = height - 28 - index * 22
        label = str(item.get(label_key, ""))
        if len(label) > 18:
            label = label[:17] + "…"
        value = float(item.get(value_key, 0))
        drawing.add(String(bar_left - 8, y + 2, label, textAnchor="end", fontName=font_name, fontSize=8, fillColor=PRIMARY))
        drawing.add(Rect(bar_left, y, width, 10, fillColor=LIGHT, strokeColor=None))
        drawing.add(Rect(bar_left, y, width * value / max_value, 10, fillColor=color, strokeColor=None))
        drawing.add(String(bar_left + width + 8, y + 2, str(int(value) if value.is_integer() else round(value, 1)), fontName=font_name, fontSize=8, fillColor=MUTED))
    return drawing


def _radar_chart(metrics: List[Dict[str, Any]], font_name: str) -> Drawing:
    if not metrics or not any(float(item.get("value", 0)) for item in metrics):
        return _empty_chart(font_name)
    drawing = Drawing(500, 250)
    center_x, center_y, radius = 250, 122, 82
    count = len(metrics)
    for level in range(1, 6):
        points: List[float] = []
        current_radius = radius * level / 5
        for index in range(count):
            angle = -math.pi / 2 + 2 * math.pi * index / count
            points.extend([
                center_x + current_radius * math.cos(angle),
                center_y + current_radius * math.sin(angle),
            ])
        drawing.add(Polygon(points, strokeColor=BORDER, fillColor=None, strokeWidth=0.6))

    value_points: List[float] = []
    for index, item in enumerate(metrics):
        angle = -math.pi / 2 + 2 * math.pi * index / count
        drawing.add(Line(
            center_x,
            center_y,
            center_x + radius * math.cos(angle),
            center_y + radius * math.sin(angle),
            strokeColor=BORDER,
            strokeWidth=0.6,
        ))
        value = max(0.0, min(100.0, float(item.get("value", 0))))
        value_radius = radius * value / 100
        value_points.extend([
            center_x + value_radius * math.cos(angle),
            center_y + value_radius * math.sin(angle),
        ])
        label_radius = radius + 25
        label_x = center_x + label_radius * math.cos(angle)
        label_y = center_y + label_radius * math.sin(angle)
        drawing.add(String(
            label_x,
            label_y,
            f"{item.get('label')} {value:.0f}",
            textAnchor="middle",
            fontName=font_name,
            fontSize=8,
            fillColor=PRIMARY,
        ))

    drawing.add(Polygon(value_points, strokeColor=ACCENT, fillColor=colors.Color(0.15, 0.39, 0.92, alpha=0.2), strokeWidth=2))
    for index in range(0, len(value_points), 2):
        drawing.add(Circle(value_points[index], value_points[index + 1], 2.5, fillColor=ACCENT, strokeColor=colors.white))
    return drawing


def _inline_markdown(text: str) -> str:
    escaped = html.escape(text)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(r"`(.+?)`", r"<font name='Courier'>\1</font>", escaped)
    return escaped


class ReportPdfService:
    """生成完整 PDF，所有图表直接使用统计快照中的数据。"""

    @classmethod
    def build(cls, report_id: str) -> str:
        report_dir = os.path.join(Config.UPLOAD_FOLDER, "reports", report_id)
        meta = _read_json(os.path.join(report_dir, "meta.json"))
        analytics = ReportAnalyticsService.ensure(report_id)
        font_name, font_label = _register_font()

        target = os.path.join(report_dir, "full_report.pdf")
        temp_path = f"{target}.tmp"
        document = ConsultingDocTemplate(
            temp_path,
            pagesize=A4,
            leftMargin=18 * mm,
            rightMargin=18 * mm,
            topMargin=23 * mm,
            bottomMargin=18 * mm,
            title=str(meta.get("outline", {}).get("title") or report_id),
            author="MiroFish",
            subject="消费者市场模拟预测完整报告",
        )
        styles = cls._styles(font_name)
        story: List[Any] = []

        title = str(meta.get("outline", {}).get("title") or "消费者市场模拟预测报告")
        summary = str(meta.get("outline", {}).get("summary") or "")
        story.extend([
            Spacer(1, 20 * mm),
            Paragraph("MIROFISH / MARKET SIMULATION REPORT", styles["brand"]),
            Spacer(1, 18 * mm),
            Paragraph(title, styles["cover_title"]),
            Spacer(1, 10 * mm),
            Paragraph("基于双平台群体智能模拟的消费者洞察与市场行动建议", styles["cover_subtitle"]),
            Spacer(1, 20 * mm),
            Paragraph(_inline_markdown(summary), styles["cover_summary"]),
            Spacer(1, 18 * mm),
            cls._meta_table(meta, analytics, styles),
            Spacer(1, 8 * mm),
            Paragraph(f"报告编号  {report_id}  ·  字体  {font_label}", styles["cover_note"]),
            PageBreak(),
        ])

        story.append(Paragraph("报告目录", styles["toc_title"]))
        story.append(Paragraph(
            "本报告采用“结论先行、数据验证、行动落地”的咨询报告结构。",
            styles["toc_intro"],
        ))
        story.append(Spacer(1, 8 * mm))
        toc = TableOfContents()
        toc.levelStyles = [styles["toc_level_1"]]
        story.append(toc)
        story.append(PageBreak())

        story.append(Paragraph("执行摘要", styles["section"]))
        story.append(Paragraph("先给决策结论，再给数据证据与行动方向", styles["section_kicker"]))
        story.append(Spacer(1, 5 * mm))
        story.append(cls._overview_table(analytics, styles))
        story.append(Spacer(1, 8 * mm))
        story.append(cls._executive_summary(summary, analytics, styles))
        story.append(Spacer(1, 7 * mm))
        story.append(cls._key_findings(analytics, styles))

        for chart_number, chart_title, chart_subtitle, drawing, source_note in cls._chart_sections(
            analytics, font_name
        ):
            chart_captions = {
                1: "每轮动作趋势",
                2: "平台动作分布",
                3: "动作类型分布",
                4: "活跃Agent排行",
                5: "消费者初始画像",
                6: "消费者购买决策偏好",
            }
            story.extend([
                PageBreak(),
                Paragraph(f"核心洞察 {chart_number:02d}", styles["eyebrow"]),
                Paragraph(chart_title, styles["section"]),
                Paragraph(chart_subtitle, styles["section_kicker"]),
                Spacer(1, 7 * mm),
                Paragraph(
                    f"图{chart_number} {chart_captions[chart_number]}",
                    styles["chart_caption"],
                ),
                Spacer(1, 2 * mm),
                cls._chart_card(drawing, source_note, styles),
            ])

        story.append(PageBreak())
        story.append(Paragraph("重点分析结论", styles["section"]))
        story.append(Paragraph(
            "按主题提炼核心判断与代表性证据，减少重复论证，便于快速阅读与决策",
            styles["section_kicker"],
        ))
        story.append(Spacer(1, 4 * mm))
        story.extend(cls._condensed_markdown_story(
            str(meta.get("markdown_content") or ""),
            styles,
        ))
        story.append(Spacer(1, 4 * mm))
        story.append(Paragraph(
            "完整分析报告原文与全部引用可通过 Markdown 导出获取。",
            styles["note"],
        ))

        story.append(PageBreak())
        story.append(Paragraph("方法论与数据附录", styles["section"]))
        story.append(Paragraph(
            "完整列示指标口径、轮次、动作、Agent、消费者画像与证据规模。",
            styles["section_kicker"],
        ))
        story.append(Spacer(1, 4 * mm))
        story.append(Paragraph("附录A 每轮统计", styles["h2"]))
        story.append(cls._appendix_table(
            analytics.get("timeline", []),
            [
                ("round_num", "轮次"),
                ("twitter_actions", "Plaza"),
                ("reddit_actions", "Community"),
                ("total_actions", "总动作"),
                ("active_agents_count", "活跃Agent"),
            ],
            styles,
        ))
        story.append(Spacer(1, 6 * mm))
        story.append(Paragraph("附录B 动作类型统计", styles["h2"]))
        story.append(cls._appendix_table(
            analytics.get("action_distribution", []),
            [("key", "动作代码"), ("label", "动作名称"), ("value", "数量")],
            styles,
        ))
        story.append(Spacer(1, 6 * mm))
        story.append(Paragraph("附录C Agent活跃度", styles["h2"]))
        story.append(cls._appendix_table(
            analytics.get("agent_statistics", analytics.get("top_agents", [])),
            [
                ("agent_id", "Agent ID"),
                ("agent_name", "名称"),
                ("twitter_actions", "Plaza"),
                ("reddit_actions", "Community"),
                ("total_actions", "总动作"),
            ],
            styles,
        ))
        story.append(Spacer(1, 6 * mm))
        story.append(Paragraph("附录D 消费者初始市场状态", styles["h2"]))
        story.append(cls._appendix_table(
            analytics.get("consumer_baseline", {}).get("dynamic_state", []),
            [("key", "指标代码"), ("label", "指标名称"), ("value", "均值"), ("sample_size", "样本数")],
            styles,
        ))
        story.append(Spacer(1, 6 * mm))
        story.append(Paragraph("附录E 消费者购买决策偏好", styles["h2"]))
        story.append(cls._appendix_table(
            analytics.get("consumer_baseline", {}).get("consumption_decision", []),
            [("key", "指标代码"), ("label", "指标名称"), ("value", "均值"), ("sample_size", "样本数")],
            styles,
        ))
        story.append(Spacer(1, 6 * mm))
        story.append(Paragraph("附录F 图谱与证据统计", styles["h2"]))
        evidence_rows = [
            {"label": "图谱节点", "value": analytics.get("graph_statistics", {}).get("nodes", 0)},
            {"label": "图谱关系", "value": analytics.get("graph_statistics", {}).get("edges", 0)},
            {"label": "工具调用", "value": analytics.get("evidence_statistics", {}).get("tool_calls", 0)},
            {"label": "报告引言", "value": analytics.get("evidence_statistics", {}).get("source_quotes", 0)},
        ]
        story.append(cls._appendix_table(evidence_rows, [("label", "项目"), ("value", "数量")], styles))
        story.append(Spacer(1, 6 * mm))
        story.append(Paragraph("指标口径说明", styles["h2"]))
        for note in analytics.get("data_quality", {}).get("notes", []):
            story.append(Paragraph(f"• {_inline_markdown(str(note))}", styles["body"]))

        def draw_page(page_canvas, doc):
            page_canvas.saveState()
            if doc.page == 1:
                page_canvas.setFillColor(NAVY)
                page_canvas.rect(0, 0, PAGE_WIDTH, PAGE_HEIGHT, fill=1, stroke=0)
                page_canvas.setFillColor(ACCENT_ALT)
                page_canvas.rect(0, PAGE_HEIGHT - 11 * mm, PAGE_WIDTH, 11 * mm, fill=1, stroke=0)
                footer_color = colors.Color(1, 1, 1, alpha=0.66)
            else:
                page_canvas.setFillColor(colors.white)
                page_canvas.rect(0, 0, PAGE_WIDTH, PAGE_HEIGHT, fill=1, stroke=0)
                page_canvas.setFont(font_name, 7.5)
                page_canvas.setFillColor(PRIMARY)
                page_canvas.drawString(18 * mm, PAGE_HEIGHT - 13 * mm, "MIROFISH / MARKET INTELLIGENCE")
                page_canvas.setFillColor(MUTED)
                page_canvas.drawRightString(PAGE_WIDTH - 18 * mm, PAGE_HEIGHT - 13 * mm, "CONSUMER MARKET FORECAST")
                page_canvas.setStrokeColor(BORDER)
                page_canvas.setLineWidth(0.5)
                page_canvas.line(18 * mm, PAGE_HEIGHT - 17 * mm, PAGE_WIDTH - 18 * mm, PAGE_HEIGHT - 17 * mm)
                footer_color = MUTED
            page_canvas.setFont(font_name, 7.3)
            page_canvas.setFillColor(footer_color)
            page_canvas.drawString(18 * mm, 10 * mm, "MIROFISH · 消费者市场预测")
            page_canvas.drawRightString(PAGE_WIDTH - 18 * mm, 10 * mm, f"{doc.page:02d}")
            page_canvas.restoreState()

        document.multiBuild(story, onFirstPage=draw_page, onLaterPages=draw_page)
        os.replace(temp_path, target)
        logger.info("完整 PDF 已生成: report_id=%s, path=%s", report_id, target)
        return target

    @staticmethod
    def _styles(font_name: str) -> Dict[str, ParagraphStyle]:
        base = getSampleStyleSheet()
        return {
            "brand": ParagraphStyle("Brand", parent=base["Normal"], fontName=font_name, fontSize=10, leading=15, textColor=colors.white, alignment=TA_LEFT, spaceAfter=5),
            "cover_title": ParagraphStyle("CoverTitle", parent=base["Title"], fontName=font_name, fontSize=27, leading=39, textColor=colors.white, alignment=TA_LEFT),
            "cover_subtitle": ParagraphStyle("CoverSubtitle", parent=base["BodyText"], fontName=font_name, fontSize=10, leading=17, textColor=colors.Color(1, 1, 1, alpha=0.72), alignment=TA_LEFT),
            "cover_summary": ParagraphStyle("CoverSummary", parent=base["BodyText"], fontName=font_name, fontSize=9.5, leading=17, textColor=colors.Color(1, 1, 1, alpha=0.76), alignment=TA_LEFT),
            "cover_note": ParagraphStyle("CoverNote", parent=base["BodyText"], fontName=font_name, fontSize=7.5, leading=12, textColor=colors.Color(1, 1, 1, alpha=0.58), alignment=TA_LEFT),
            "section": ParagraphStyle("SectionTitle", parent=base["Heading1"], fontName=font_name, fontSize=21, leading=30, textColor=PRIMARY, spaceBefore=5, spaceAfter=5),
            "section_kicker": ParagraphStyle("SectionKicker", parent=base["BodyText"], fontName=font_name, fontSize=9, leading=15, textColor=MUTED, spaceAfter=5),
            "eyebrow": ParagraphStyle("Eyebrow", parent=base["BodyText"], fontName=font_name, fontSize=8, leading=12, textColor=CORAL, spaceAfter=5),
            "chart_caption": ParagraphStyle("ChartCaption", parent=base["BodyText"], fontName=font_name, fontSize=9, leading=13, textColor=PRIMARY),
            "toc_title": ParagraphStyle("TocTitle", parent=base["Heading1"], fontName=font_name, fontSize=23, leading=32, textColor=PRIMARY, spaceBefore=8, spaceAfter=7),
            "toc_intro": ParagraphStyle("TocIntro", parent=base["BodyText"], fontName=font_name, fontSize=9, leading=15, textColor=MUTED),
            "toc_level_1": ParagraphStyle("TocLevel1", parent=base["BodyText"], fontName=font_name, fontSize=10.5, leading=20, textColor=PRIMARY, leftIndent=0, firstLineIndent=0, spaceBefore=4),
            "h1": ParagraphStyle("H1CN", parent=base["Heading1"], fontName=font_name, fontSize=17, leading=24, textColor=PRIMARY, spaceBefore=9, spaceAfter=7),
            "h2": ParagraphStyle("H2CN", parent=base["Heading2"], fontName=font_name, fontSize=13, leading=19, textColor=PRIMARY, spaceBefore=8, spaceAfter=5),
            "h3": ParagraphStyle("H3CN", parent=base["Heading3"], fontName=font_name, fontSize=11, leading=17, textColor=PRIMARY, spaceBefore=5, spaceAfter=3),
            "body": ParagraphStyle("BodyCN", parent=base["BodyText"], fontName=font_name, fontSize=9.5, leading=16, textColor=colors.HexColor("#334155"), alignment=TA_LEFT, spaceAfter=5),
            "quote": ParagraphStyle("QuoteCN", parent=base["BodyText"], fontName=font_name, fontSize=9, leading=15, leftIndent=8 * mm, rightIndent=5 * mm, borderColor=ACCENT_ALT, borderWidth=1.8, borderPadding=7, backColor=LIGHT, textColor=colors.HexColor("#475569"), spaceAfter=7),
            "insight_title": ParagraphStyle("InsightTitle", parent=base["BodyText"], fontName=font_name, fontSize=10.5, leading=16, textColor=PRIMARY, spaceAfter=4),
            "insight_body": ParagraphStyle("InsightBody", parent=base["BodyText"], fontName=font_name, fontSize=9, leading=15, textColor=colors.HexColor("#334155"), spaceAfter=3),
            "insight_evidence": ParagraphStyle("InsightEvidence", parent=base["BodyText"], fontName=font_name, fontSize=8, leading=13, textColor=MUTED),
            "note": ParagraphStyle("NoteCN", parent=base["BodyText"], fontName=font_name, fontSize=8, leading=13, textColor=MUTED, spaceAfter=4),
            "card_title": ParagraphStyle("CardTitle", parent=base["BodyText"], fontName=font_name, fontSize=10.5, leading=16, textColor=PRIMARY, spaceAfter=3),
            "card_body": ParagraphStyle("CardBody", parent=base["BodyText"], fontName=font_name, fontSize=8.5, leading=14, textColor=SLATE, spaceAfter=2),
            "summary_white": ParagraphStyle("SummaryWhite", parent=base["BodyText"], fontName=font_name, fontSize=9, leading=16, textColor=colors.white),
            "table": ParagraphStyle("TableCN", parent=base["BodyText"], fontName=font_name, fontSize=7.5, leading=10, textColor=PRIMARY),
            "table_header": ParagraphStyle("TableHeaderCN", parent=base["BodyText"], fontName=font_name, fontSize=7.5, leading=10, textColor=colors.white),
        }

    @staticmethod
    def _meta_table(meta: Dict[str, Any], analytics: Dict[str, Any], styles: Dict[str, ParagraphStyle]) -> Table:
        overview = analytics["overview"]
        rows = [
            ["报告编号", meta.get("report_id", "-"), "模拟编号", meta.get("simulation_id", "-")],
            ["完成轮次", overview.get("completed_rounds", 0), "Agent数量", overview.get("total_agents", 0)],
            ["生成时间", str(meta.get("completed_at") or "-")[:19].replace("T", " "), "报告状态", meta.get("status", "-")],
        ]
        table = Table(rows, colWidths=[24 * mm, 54 * mm, 24 * mm, 54 * mm])
        table.setStyle(TableStyle([
            ("FONTNAME", (0, 0), (-1, -1), styles["table"].fontName),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("TEXTCOLOR", (0, 0), (-1, -1), colors.white),
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#173A5E")),
            ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#1F4A72")),
            ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#1F4A72")),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.Color(1, 1, 1, alpha=0.18)),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 7),
            ("RIGHTPADDING", (0, 0), (-1, -1), 7),
            ("TOPPADDING", (0, 0), (-1, -1), 7),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ]))
        return table

    @staticmethod
    def _overview_table(analytics: Dict[str, Any], styles: Dict[str, ParagraphStyle]) -> Table:
        overview = analytics["overview"]
        graph = analytics.get("graph_statistics", {})
        cards = [
            ("总动作", _metric_value(overview.get("total_actions"))),
            ("活跃Agent", f"{overview.get('active_agents', 0)} / {overview.get('total_agents', 0)}"),
            ("活跃率", _metric_value(overview.get("active_agent_rate"), "%")),
            ("互动动作占比", _metric_value(overview.get("interaction_action_rate"), "%")),
            ("峰值轮次", _metric_value(overview.get("peak_round"))),
            ("峰值动作", _metric_value(overview.get("peak_round_actions"))),
            ("图谱节点", _metric_value(graph.get("nodes"))),
            ("图谱关系", _metric_value(graph.get("edges"))),
        ]
        rows = []
        for index in range(0, len(cards), 4):
            label_row = [Paragraph(cards[i][0], styles["note"]) for i in range(index, min(index + 4, len(cards)))]
            value_row = [Paragraph(f"<b>{cards[i][1]}</b>", styles["h2"]) for i in range(index, min(index + 4, len(cards)))]
            rows.extend([label_row, value_row])
        table = Table(rows, colWidths=[CONTENT_WIDTH / 4] * 4)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.white),
            ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#EDF4FF")),
            ("BACKGROUND", (1, 0), (1, -1), colors.HexColor("#ECFDF8")),
            ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#FFF1ED")),
            ("BACKGROUND", (3, 0), (3, -1), colors.HexColor("#FFF8DF")),
            ("BOX", (0, 0), (-1, -1), 0.7, BORDER),
            ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.white),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        return table

    @staticmethod
    def _executive_summary(
        summary: str,
        analytics: Dict[str, Any],
        styles: Dict[str, ParagraphStyle],
    ) -> Table:
        overview = analytics["overview"]
        platform = max(
            analytics.get("platform_distribution", []),
            key=lambda item: item.get("value", 0),
            default={"label": "-", "value": 0},
        )
        total = overview.get("total_actions", 0)
        platform_rate = platform.get("value", 0) / total * 100 if total else 0
        body = (
            f"<b>报告结论</b><br/>{_inline_markdown(summary or '暂无摘要')}<br/><br/>"
            f"<b>证据基础</b><br/>本次模拟完成 {overview.get('completed_rounds', 0)} 轮，"
            f"记录 {total} 条动作；{platform.get('label', '-')}贡献 {platform_rate:.1f}% 的讨论动作。"
        )
        table = Table([[Paragraph(body, styles["summary_white"])]], colWidths=[CONTENT_WIDTH])
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), NAVY),
            ("BOX", (0, 0), (-1, -1), 0, NAVY),
            ("LEFTPADDING", (0, 0), (-1, -1), 10 * mm),
            ("RIGHTPADDING", (0, 0), (-1, -1), 10 * mm),
            ("TOPPADDING", (0, 0), (-1, -1), 8 * mm),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 8 * mm),
        ]))
        return table

    @staticmethod
    def _key_findings(analytics: Dict[str, Any], styles: Dict[str, ParagraphStyle]) -> Table:
        overview = analytics["overview"]
        total = overview.get("total_actions", 0)
        dominant_platform = max(
            analytics.get("platform_distribution", []),
            key=lambda item: item.get("value", 0),
            default={"label": "-", "value": 0},
        )
        dominant_rate = dominant_platform.get("value", 0) / total * 100 if total else 0
        baseline = analytics.get("consumer_baseline", {}).get("dynamic_state", [])
        strongest_metric = max(baseline, key=lambda item: item.get("value", 0), default={"label": "-", "value": 0})
        findings = [
            (
                "01  传播节奏",
                f"R{overview.get('peak_round', '-')}达到讨论峰值，单轮产生{overview.get('peak_round_actions', 0)}条动作。",
            ),
            (
                "02  平台重心",
                f"{dominant_platform.get('label', '-')}贡献{dominant_rate:.1f}%的动作，是主要讨论承载平台。",
            ),
            (
                "03  消费者信号",
                f"初始画像中“{strongest_metric.get('label', '-')}”最高，均值为{strongest_metric.get('value', 0)}。",
            ),
        ]
        cells = [
            [
                Paragraph(title, styles["card_title"]),
                Paragraph(body, styles["card_body"]),
            ]
            for title, body in findings
        ]
        table = Table([cells], colWidths=[CONTENT_WIDTH / 3] * 3)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.white),
            ("BOX", (0, 0), (-1, -1), 0.7, BORDER),
            ("INNERGRID", (0, 0), (-1, -1), 0.7, BORDER),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6 * mm),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6 * mm),
            ("TOPPADDING", (0, 0), (-1, -1), 6 * mm),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6 * mm),
        ]))
        return table

    @staticmethod
    def _chart_sections(
        analytics: Dict[str, Any],
        font_name: str,
    ) -> List[tuple[int, str, str, Drawing, str]]:
        overview = analytics["overview"]
        total = overview.get("total_actions", 0)
        platforms = analytics.get("platform_distribution", [])
        dominant_platform = max(platforms, key=lambda item: item.get("value", 0), default={"label": "-", "value": 0})
        dominant_rate = dominant_platform.get("value", 0) / total * 100 if total else 0
        actions = analytics.get("action_distribution", [])
        top_action = actions[0] if actions else {"label": "暂无动作", "value": 0}
        agents = analytics.get("top_agents", [])
        top_agent = agents[0] if agents else {"agent_name": "暂无Agent", "total_actions": 0}
        baseline = analytics.get("consumer_baseline", {}).get("dynamic_state", [])
        top_baseline = max(baseline, key=lambda item: item.get("value", 0), default={"label": "暂无指标", "value": 0})
        decisions = analytics.get("consumer_baseline", {}).get("consumption_decision", [])
        top_decision = max(decisions, key=lambda item: item.get("value", 0), default={"label": "暂无指标", "value": 0})
        return [
            (
                1,
                f"热度在R{overview.get('peak_round', '-')}达到峰值，单轮产生{overview.get('peak_round_actions', 0)}条动作",
                "观察传播节奏，识别需要提前准备内容、客服与风险响应的关键窗口。",
                _line_chart(analytics.get("timeline", []), font_name),
                "数据来源：Plaza与Community落盘动作日志；空白轮次按0计。",
            ),
            (
                2,
                f"{dominant_platform.get('label', '-')}承担{dominant_rate:.1f}%的动作，是主要讨论阵地",
                "平台占比用于判断内容深度、传播速度与资源投放的优先顺序。",
                _pie_chart(platforms, font_name),
                "数据来源：双平台动作日志；占比按累计动作数计算。",
            ),
            (
                3,
                f"“{top_action.get('label', '-')}”是最常见行为，共出现{top_action.get('value', 0)}次",
                "动作结构反映市场讨论更偏向内容生产、互动扩散还是信息检索。",
                _horizontal_bars(actions, font_name, "label", "value", color=ACCENT),
                "数据来源：动作类型聚合；图中展示全部已发生动作类型。",
            ),
            (
                4,
                f"{top_agent.get('agent_name', '-')}成为最活跃传播节点，共产生{top_agent.get('total_actions', 0)}条动作",
                "高活跃节点可用于识别潜在意见领袖、渠道放大器与风险扩散源。",
                _horizontal_bars(agents, font_name, "agent_name", "total_actions", color=ACCENT_ALT),
                "数据来源：Agent动作聚合；图中展示活跃度前10名。",
            ),
            (
                5,
                f"消费者初始“{top_baseline.get('label', '-')}”最高，均值为{top_baseline.get('value', 0)}",
                "该图描述模拟开始前的市场心理基础，用于解释后续传播与选择行为。",
                _radar_chart(baseline, font_name),
                "数据来源：消费者初始画像；指标为样本均值，不代表最终购买结果。",
            ),
            (
                6,
                f"“{top_decision.get('label', '-')}”达到{top_decision.get('value', 0)}，是最突出的决策倾向",
                "决策偏好帮助产品团队确定价值主张、价格表达和渠道内容重点。",
                _horizontal_bars(decisions, font_name, "label", "value", color=colors.HexColor("#8B5CF6")),
                "数据来源：消费者初始购买决策画像；指标范围为0至100。",
            ),
        ]

    @staticmethod
    def _chart_card(
        drawing: Drawing,
        source_note: str,
        styles: Dict[str, ParagraphStyle],
    ) -> Table:
        table = Table(
            [[drawing], [Paragraph(source_note, styles["note"])]],
            colWidths=[CONTENT_WIDTH],
        )
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), LIGHT),
            ("BACKGROUND", (0, 1), (-1, 1), colors.white),
            ("BOX", (0, 0), (-1, -1), 0.7, BORDER),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, 0), 5 * mm),
            ("BOTTOMPADDING", (0, 0), (-1, 0), 5 * mm),
            ("TOPPADDING", (0, 1), (-1, 1), 4 * mm),
            ("BOTTOMPADDING", (0, 1), (-1, 1), 4 * mm),
            ("LEFTPADDING", (0, 1), (-1, 1), 6 * mm),
            ("RIGHTPADDING", (0, 1), (-1, 1), 6 * mm),
        ]))
        return table

    @staticmethod
    def _markdown_story(markdown: str, styles: Dict[str, ParagraphStyle]) -> List[Any]:
        story: List[Any] = []
        paragraph_lines: List[str] = []

        def flush() -> None:
            if paragraph_lines:
                text = " ".join(line.strip() for line in paragraph_lines)
                story.append(Paragraph(_inline_markdown(text), styles["body"]))
                paragraph_lines.clear()

        for raw_line in markdown.splitlines():
            line = raw_line.strip()
            if not line:
                flush()
                continue
            if line == "---":
                flush()
                story.append(Spacer(1, 3 * mm))
                continue
            if line.startswith("### "):
                flush()
                story.append(Paragraph(_inline_markdown(line[4:]), styles["h3"]))
            elif line.startswith("## "):
                flush()
                story.append(Paragraph(_inline_markdown(line[3:]), styles["h2"]))
            elif line.startswith("# "):
                flush()
                story.append(Paragraph(_inline_markdown(line[2:]), styles["h1"]))
            elif line.startswith("> "):
                flush()
                story.append(Paragraph(_inline_markdown(line[2:]), styles["quote"]))
            elif re.match(r"^[-*]\s+", line):
                flush()
                story.append(Paragraph("• " + _inline_markdown(line[2:]), styles["body"]))
            elif re.match(r"^\d+[.)]\s+", line):
                flush()
                story.append(Paragraph(_inline_markdown(line), styles["body"]))
            else:
                paragraph_lines.append(line)
        flush()
        return story

    @staticmethod
    def _condensed_markdown_story(
        markdown: str,
        styles: Dict[str, ParagraphStyle],
    ) -> List[Any]:
        """将长篇报告压缩为章节观点卡，完整原文继续保留在 Markdown 导出中。"""
        sections: List[Dict[str, Any]] = []
        current_section: Dict[str, Any] | None = None
        current_insight: Dict[str, str] | None = None

        def clean(text: str) -> str:
            value = " ".join(line.strip() for line in text.splitlines())
            value = re.sub(r"^>\s*", "", value)
            value = re.sub(r"^\*\*(.+?)\*\*$", r"\1", value)
            return value.strip().strip('"')

        def shorten(text: str, limit: int) -> str:
            value = clean(text)
            if len(value) <= limit:
                return value
            sentence = re.split(r"(?<=[。！？.!?])", value)[0].strip()
            if sentence and len(sentence) <= limit:
                return sentence
            return value[:limit].rstrip("，,；;：:。.") + "…"

        for raw_block in re.split(r"\n\s*\n", markdown):
            block = raw_block.strip()
            if not block or block == "---" or block.startswith("# "):
                continue
            if block.startswith("## "):
                current_section = {
                    "title": clean(block[3:]),
                    "intro": "",
                    "insights": [],
                }
                sections.append(current_section)
                current_insight = None
                continue
            if current_section is None:
                continue
            if re.fullmatch(r"\*\*.+?\*\*", block, flags=re.DOTALL):
                current_insight = {
                    "title": clean(block),
                    "body": "",
                    "evidence": "",
                }
                current_section["insights"].append(current_insight)
                continue
            if block.startswith(">"):
                if current_insight is not None and not current_insight["evidence"]:
                    current_insight["evidence"] = shorten(block, 96)
                continue
            if current_insight is not None and not current_insight["body"]:
                current_insight["body"] = shorten(block, 128)
            elif not current_section["intro"]:
                current_section["intro"] = shorten(block, 150)

        story: List[Any] = []
        for section_index, section in enumerate(sections):
            if section_index:
                story.append(PageBreak())
            story.append(Paragraph(
                f"{section_index + 1:02d} / {_inline_markdown(section['title'])}",
                styles["h2"],
            ))
            if section["intro"]:
                story.append(Paragraph(
                    _inline_markdown(section["intro"]),
                    styles["body"],
                ))
                story.append(Spacer(1, 3 * mm))

            insights = section["insights"][:4]
            for insight_index, insight in enumerate(insights):
                card_content: List[Any] = [
                    Paragraph(
                        f"{insight_index + 1:02d}  {_inline_markdown(insight['title'])}",
                        styles["insight_title"],
                    )
                ]
                if insight["body"]:
                    card_content.append(Paragraph(
                        _inline_markdown(insight["body"]),
                        styles["insight_body"],
                    ))
                if insight["evidence"]:
                    card_content.append(Paragraph(
                        "代表性证据：" + _inline_markdown(insight["evidence"]),
                        styles["insight_evidence"],
                    ))
                card = Table([[card_content]], colWidths=[CONTENT_WIDTH])
                card.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, -1), LIGHT),
                    ("BOX", (0, 0), (-1, -1), 0.6, BORDER),
                    ("LINEBEFORE", (0, 0), (0, -1), 3, ACCENT),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                    ("TOPPADDING", (0, 0), (-1, -1), 8),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ]))
                story.extend([KeepTogether([card]), Spacer(1, 4 * mm)])
        return story

    @staticmethod
    def _appendix_table(
        rows: Iterable[Dict[str, Any]],
        columns: List[tuple[str, str]],
        styles: Dict[str, ParagraphStyle],
    ) -> LongTable:
        data = [[Paragraph(label, styles["table_header"]) for _key, label in columns]]
        for row in rows:
            data.append([
                Paragraph(_inline_markdown(str(row.get(key, ""))), styles["table"])
                for key, _label in columns
            ])
        if len(data) == 1:
            data.append([Paragraph("暂无有效数据", styles["table"])] + [""] * (len(columns) - 1))
        widths = [CONTENT_WIDTH / len(columns)] * len(columns)
        table = LongTable(data, colWidths=widths, repeatRows=1)
        table.setStyle(TableStyle([
            ("FONTNAME", (0, 0), (-1, -1), styles["table"].fontName),
            ("BACKGROUND", (0, 0), (-1, 0), PRIMARY),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.4, BORDER),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT]),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        return table
