"""不依赖模型的保守文档分类；只提供线索，不删除输入内容。"""
import re
from app.utils.document_model import Document


def classify_document(document: Document) -> dict:
    lines = []
    table_rows = []
    for block in document.blocks:
        if block.text:
            lines.extend(block.text.splitlines())
        if block.rows:
            table_rows.extend(block.rows)
            lines.extend(" ".join(row) for row in block.rows)
    text = "\n".join(lines)
    qids = set(re.findall(r"(?:^|\s)([A-Z]{1,3}\d+(?:-\d+)?)\s*[.、:：\s]", text, re.M))
    survey_title = bool(re.search(r"问卷|questionnaire|survey", text, re.I))
    numeric_questions = bool(re.search(r"^\s*\d+[.、)]\s*\S", text, re.M))
    question_signal = len(qids) >= 2 or (survey_title and (bool(qids) or numeric_questions))
    response_header = bool(table_rows and re.search(r"受访者编号|答卷编号|提交时间|respondent[_ ]?id|response[_ ]?id", " ".join(table_rows[0]), re.I))
    filled = bool(re.search(r"(?:^|\n)\s*(?:您的答案|已填写答案|回答|答案|answer)\s*[:：]\s*\S|[☑✓✔]", text, re.I))
    if response_header and len(table_rows) >= 3:
        kind, confidence, reason = "response_data", 0.9, "表格具有答卷标识列及多行记录；不得作为模拟答案"
    elif question_signal and filled:
        kind, confidence, reason = "filled_questionnaire", 0.8, "发现题目结构及已填写答案标记，需确认如何处理既有答案"
    elif question_signal:
        kind, confidence, reason = "blank_questionnaire", 0.75, "发现问卷题号与题目结构；仅为规则判断，仍需完整性校验"
    elif re.search(r"配额|quota", text, re.I) and re.search(r"%|比例|样本|total", text, re.I):
        kind, confidence, reason = "quota_attachment", 0.8, "发现样本配额信息，应与正文合并，不丢弃附件"
    else:
        kind, confidence, reason = "unknown", 0.0, "现有规则无法可靠判定，保留全部内容供后续识别"
    return {"doc_type": kind, "confidence": confidence, "reason": reason, "doc_id": document.doc_id}
