"""益普索（Ipsos）格式问卷解析器。

将益普索市场调研问卷的 ``.xlsx`` 文件解析为结构化 ``questionnaire.json``。
首期仅支持 ``.xlsx``（openpyxl），不承诺 ``.xls``。

解析原则（与 ``questionnaire.schema.json`` 配套）：

- 原问卷编码忠实保留；缺失编码只生成内部 ``option_id``，绝不补造。
- 终止 / 跳转 / 显示条件统一建模为 ``routing_rules``。
- 交叉配额同时保存 ``raw`` 原文与 ``parsed`` 结构化条件。
- 问卷设计样本量（``design_sample_size``）与实际模拟 Agent 数量
  （``simulation_sample_size``）分开。
- 每个题目 / 选项 / 配额行附带 ``evidence``（sheet + 单元格）供溯源。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PARSER_VERSION = "0.1.0"
SCHEMA_VERSION = "1.0"

# 题型枚举（与 questionnaire.schema.json 的 question.type 一致）
TYPE_INSTRUCTION = "instruction"
TYPE_SINGLE = "single_choice"
TYPE_MULTI = "multiple_choice"
TYPE_RANKING = "ranking"
TYPE_MULTI_RANK = "multi_rank"
TYPE_MATRIX_SCALE = "matrix_scale"
TYPE_MATRIX_SINGLE = "matrix_single"
TYPE_PIPED = "piped"

# 大纲（索引）sheet 的章节前缀 -> 稳定章节 id
SECTION_IDS = {
    "T0": "intro",
    "S": "screening",
    "A": "decision",
    "B": "battery",
    "C": "ai",
    "D": "waterproof_quiet",
}

# 详细 sheet 名 -> 章节前缀
DETAIL_SHEET_PREFIX = {
    "S-用户画像": "S",
    "A-决策逻辑": "A",
    "B-续航模块": "B",
    "C-AI模块": "C",
    "D-防水静音模块": "D",
}

# 题号：S1 / S13 / B3-1 / C4-1 / S7-1（带连字符）
_QID_RE = re.compile(r"^([STABCD]\d+)(?:-(\d+))?$")
# 纯数字选项编码
_OPTION_CODE_RE = re.compile(r"^\d+$")
# 城市列表分隔符
_CITY_SEP_RE = re.compile(r"[、，,]")
# 题干实质差异检测：数字 + 时间/价格单位，或价格关键词（用于大纲 vs 详表冲突）
_SUBSTANTIVE_TIME_RE = re.compile(r"\d+\s*(?:个)?\s*(?:月|年|天|周|小时)")
_SUBSTANTIVE_MONEY_RE = re.compile(r"\d+\s*元")
_SUBSTANTIVE_PRICE_KW = ("加价", "涨价", "降价", "价格", "费用", "支付", "付费", "折扣")


def _strip(value: Any) -> Optional[str]:
    """将单元格值归一化为非空字符串，空值返回 None。"""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _cell(row: tuple, index: int) -> Optional[str]:
    if index >= len(row):
        return None
    return _strip(row[index])


def _coord(col_letter: str, row_index: int) -> str:
    """返回形如 B4 的单元格坐标（row_index 从 1 开始）。"""
    return f"{col_letter}{row_index}"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# --------------------------------------------------------------------------- #
# 题型判定
# --------------------------------------------------------------------------- #
def determine_type(
    qid: str,
    text: str,
    detail_note: Optional[str],
    coarse_type: Optional[str],
    has_sub_questions: bool,
) -> str:
    """结合结构特征、详细 sheet 题型说明与大纲粗粒度题型判定最终题型。

    优先级：管道题 > 矩阵单选子题 > 量表 > 多选+排序 > 排序 > 说明文本 > 多选 > 单选。
    """
    note = detail_note or ""
    coarse = coarse_type or ""
    if "【" in (text or ""):
        return TYPE_PIPED
    if has_sub_questions:
        return TYPE_MATRIX_SINGLE
    if "量表" in note or coarse == "量表":
        return TYPE_MATRIX_SCALE
    if "排序" in note or coarse == "排序":
        if "多选" in note or coarse == "多选":
            return TYPE_MULTI_RANK
        return TYPE_RANKING
    if coarse == "说明文本" or qid == "T0":
        return TYPE_INSTRUCTION
    if "多选" in note or coarse == "多选":
        return TYPE_MULTI
    return TYPE_SINGLE


def parse_max_selections(note: Optional[str]) -> Optional[int]:
    """从题型说明中解析最多/至多选 N 项。"""
    note = note or ""
    m = re.search(r"(?:最多选|至多选)\s*(\d+)\s*(?:项|个)", note)
    if m:
        return int(m.group(1))
    return None


def parse_scale(text: Optional[str]) -> Optional[Dict[str, Any]]:
    """从题干中解析量表定义，如“1分=完全不困扰，5分=非常困扰”。"""
    text = text or ""
    m = re.search(r"(\d+)\s*分\s*=\s*([^，,）)\s]+)[，,]\s*(\d+)\s*分\s*=\s*([^）)]+)", text)
    if not m:
        return None
    return {
        "min": int(m.group(1)),
        "max": int(m.group(3)),
        "min_label": m.group(2).strip(),
        "max_label": m.group(4).strip(),
    }


# --------------------------------------------------------------------------- #
# 答题者条件与选项说明
# --------------------------------------------------------------------------- #
def parse_respondent_condition(raw: Optional[str]) -> Dict[str, Any]:
    """解析答题者条件为结构化表达，同时保留原文。"""
    text = (raw or "").strip()
    if text in {"", "所有人", "所有受访者"}:
        return {"raw": text or "所有人", "parsed": {"operator": "all"}}
    m = re.search(r"([STABCD]\d+)\s*([=≠])\s*(\d+)", text)
    if m:
        qid, op, val = m.group(1), m.group(2), m.group(3)
        return {
            "raw": text,
            "parsed": {
                "operator": "equals" if op == "=" else "not_equals",
                "qid": qid,
                "value": val,
            },
        }
    return {"raw": text, "parsed": {"operator": "unknown", "raw": text}}


def parse_option_attr(note: Optional[str], text: Optional[str]) -> Dict[str, bool]:
    """从选项级说明与文案推导选项属性：置底 / 排他 / 其他请注明。"""
    note = note or ""
    text = text or ""
    return {
        "fixed_bottom": "置底" in note,
        "exclusive": "排他" in note,
        "open_end": ("请注明" in text) or ("____" in text),
    }


def _termination_kind(note: Optional[str]) -> Optional[str]:
    """从选项级说明推导终止类型：selected / not_selected。"""
    note = note or ""
    if "没选的终止" in note:
        return "not_selected"
    if "选中终止" in note or "选此项终止" in note:
        return "selected"
    return None


def _option_id(qid: str, code: Optional[str], row_index: int) -> str:
    """生成稳定内部 option_id；有编码用 qid_code，缺失用 qid_row_N。"""
    if code is not None:
        return f"{qid}_{code}"
    return f"{qid}_row_{row_index}"


def _norm_text(text: Optional[str]) -> str:
    """归一化文本用于比较：去首尾空白并压缩所有空白。"""
    return re.sub(r"\s+", "", (text or "").strip())


def _substantive_markers(text: Optional[str]) -> set:
    """抽取题干中的实质语义标记：时间/价格数量与价格关键词。

    用于判定大纲与详表差异是否涉及“时间 / 价格”等实质内容，
    而非“目前 / 当下”之类的措辞润色。
    """
    text = text or ""
    markers = set()
    markers.update(m.group(0) for m in _SUBSTANTIVE_TIME_RE.finditer(text))
    markers.update(m.group(0) for m in _SUBSTANTIVE_MONEY_RE.finditer(text))
    for kw in _SUBSTANTIVE_PRICE_KW:
        if kw in text:
            markers.add(kw)
    return markers


def _is_substantive_conflict(outline_text: Optional[str], detail_text: Optional[str]) -> bool:
    """大纲与详表题干是否构成实质冲突（时间 / 价格等语义变化）。"""
    if _norm_text(outline_text) == _norm_text(detail_text):
        return False
    return _substantive_markers(outline_text) != _substantive_markers(detail_text)


# --------------------------------------------------------------------------- #
# 配额条件
# --------------------------------------------------------------------------- #
def parse_single_condition(part: str) -> Dict[str, Any]:
    """解析单条判断逻辑，如 S6=4、S8=上海、深圳、S11=1-5。"""
    part = part.strip()
    m = re.match(r"^([STABCD]\d+)(?:[^=]*?)=\s*(.+)$", part)
    if not m:
        return {"operator": "unknown", "raw": part}
    qid, value = m.group(1), m.group(2).strip()
    if re.fullmatch(r"\d+", value):
        return {"qid": qid, "operator": "equals", "value": value}
    if re.fullmatch(r"\d+\s*-\s*\d+", value):
        lo, hi = re.split(r"\s*-\s*", value)
        return {"qid": qid, "operator": "in_range", "value": [lo, hi]}
    cities = [c.strip() for c in _CITY_SEP_RE.split(value) if c.strip()]
    return {"qid": qid, "operator": "in", "value": cities}


def parse_quota_condition(raw: Optional[str]) -> Optional[Dict[str, Any]]:
    """解析配额判断逻辑；支持多条件（且）组合。"""
    text = (raw or "").strip()
    if not text:
        return None
    parts = [p for p in re.split(r"[且]", text) if p.strip()]
    if len(parts) == 1:
        return parse_single_condition(parts[0])
    return {
        "operator": "and",
        "conditions": [parse_single_condition(p) for p in parts],
    }


# --------------------------------------------------------------------------- #
# 主解析器
# --------------------------------------------------------------------------- #
class SurveyParser:
    """益普索问卷解析器。"""

    def __init__(self) -> None:
        self._issues: List[Dict[str, Any]] = []
        self._notes: List[Dict[str, Any]] = []

    # -- 对外入口 ---------------------------------------------------------- #
    def parse(self, file_path: str) -> Dict[str, Any]:
        # 每次解析使用独立状态，避免复用同一实例时问题累积、污染历史结果。
        self._issues = []
        self._notes = []
        try:
            import openpyxl
        except ImportError as exc:  # pragma: no cover - 依赖缺失时提示
            raise ImportError("需要安装 openpyxl: pip install openpyxl") from exc

        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"文件不存在: {file_path}")
        if path.suffix.lower() != ".xlsx":
            raise ValueError(f"首期仅支持 .xlsx 问卷文件: {path.suffix}")

        wb = openpyxl.load_workbook(file_path, data_only=True)

        sections, outline_index = self._parse_outline(wb["大纲"])
        questions = self._parse_detail_sheets(wb, outline_index)
        quota, cities = self._parse_quota(wb["配额表"])
        self._merge_city_options(questions, cities)
        self._finalize_questions(questions)

        self._note(
            "QUESTION_SPLIT",
            "S7 按选购状态拆分为 S7-1（已购）与 S7-2（意向），共用配额维度 S7。",
            {"sheet": "S-用户画像", "cell": "B42"},
        )
        self._note(
            "PIPED_QUESTION",
            "C4-1 为管道/循环题，条件 C4≠99，题干含【依次插入C4选中选项】占位符。",
            {"sheet": "C-AI模块", "cell": "B35"},
        )
        self._note(
            "MATRIX_SUBQUESTION",
            "B3/B4 为矩阵单选子题；B2 为矩阵量表。",
            {"sheet": "B-续航模块", "cell": "B20"},
        )

        return {
            "meta": {
                "schema_version": SCHEMA_VERSION,
                "parser_version": PARSER_VERSION,
                "source_file": path.name,
                "parsed_at": _now_iso(),
                "survey_title": self._survey_title(wb),
                "survey_intro": self._survey_intro(wb),
                "sheets": wb.sheetnames,
            },
            "sections": sections,
            "questions": questions,
            "quota": quota,
            "cities": cities,
            "parse_quality": self._parse_quality(sections, questions),
        }

    # -- 工具 -------------------------------------------------------------- #
    @staticmethod
    def _survey_title(wb) -> Optional[str]:
        return _strip(wb["S-用户画像"].cell(row=1, column=1).value)

    @staticmethod
    def _survey_intro(wb) -> Optional[str]:
        return _strip(wb["S-用户画像"].cell(row=2, column=1).value)

    def _warn(self, code: str, message: str, location: Dict[str, str], resolution: str) -> None:
        self._issues.append(
            {
                "code": code,
                "severity": "warning",
                "location": location,
                "message": message,
                "resolution": resolution,
            }
        )

    def _error(self, code: str, message: str, location: Dict[str, str], resolution: str) -> None:
        """阻断级错误：不完整 / 冲突问卷不应静默进入下一阶段。"""
        self._issues.append(
            {
                "code": code,
                "severity": "error",
                "location": location,
                "message": message,
                "resolution": resolution,
            }
        )

    def _info(self, code: str, message: str, location: Dict[str, str], resolution: str) -> None:
        self._issues.append(
            {
                "code": code,
                "severity": "info",
                "location": location,
                "message": message,
                "resolution": resolution,
            }
        )

    def _note(self, code: str, message: str, location: Dict[str, str]) -> None:
        self._notes.append({"code": code, "message": message, "location": location})

    def _parse_quality(self, sections: List[dict], questions: List[dict]) -> Dict[str, Any]:
        warnings = [i for i in self._issues if i["severity"] == "warning"]
        infos = [i for i in self._issues if i["severity"] == "info"]
        errors = [i for i in self._issues if i["severity"] == "error"]
        return {
            "summary": {
                "sections_parsed": len(sections),
                "questions_parsed": len(questions),
                "errors": len(errors),
                "warnings": len(warnings),
                "info": len(infos),
                "notes": len(self._notes),
            },
            "issues": self._issues,
            "notes": self._notes,
        }

    # -- 大纲 -------------------------------------------------------------- #
    def _parse_outline(self, ws) -> Tuple[List[dict], Dict[str, dict]]:
        sections: List[dict] = []
        index: Dict[str, dict] = {}
        for row_index, row in enumerate(ws.iter_rows(min_row=1, values_only=True), start=1):
            a = _cell(row, 0)
            b = _cell(row, 1)
            d = _cell(row, 3)
            e = _cell(row, 4)
            if not a:
                continue
            section_m = re.match(r"^([STABCD]0?)[\.、]\s*(.+)$", a)
            if section_m:
                ref, title = section_m.group(1), section_m.group(2).strip()
                sections.append(
                    {
                        "id": SECTION_IDS.get(ref, ref.lower()),
                        "title": title,
                        "section_ref": ref,
                        "source_sheet": "大纲",
                        "header_cell": _coord("A", row_index),
                    }
                )
                continue
            if _QID_RE.fullmatch(a) and b:
                index[a] = {
                    "coarse_type": b,
                    "text": d,
                    "note": e,
                    "cell": _coord("A", row_index),
                }
        return sections, index

    # -- 详细 sheet -------------------------------------------------------- #
    def _parse_detail_sheets(self, wb, outline_index: Dict[str, dict]) -> List[dict]:
        questions: List[dict] = []
        for sheet_name, prefix in DETAIL_SHEET_PREFIX.items():
            if sheet_name not in wb.sheetnames:
                self._error(
                    "DETAIL_SHEET_MISSING",
                    f"详细工作表“{sheet_name}”缺失，对应章节的题目未被解析。",
                    {"sheet": "大纲", "cell": ""},
                    "manual_fix_required",
                )
                continue
            questions.extend(self._parse_detail_sheet(wb[sheet_name], sheet_name, prefix, outline_index))
        # 大纲中的说明文本（T0）没有进入详细 sheet，单独补在开头。
        for qid, info in outline_index.items():
            if info.get("coarse_type") == "说明文本":
                questions.insert(0, self._make_instruction(qid, info))
        self._check_outline_coverage(outline_index, questions)
        return questions

    def _check_outline_coverage(self, outline_index: Dict[str, dict], questions: List[dict]) -> None:
        """对照大纲检查题目覆盖：大纲中有、详表中无的题目记为阻断错误。"""
        parsed_bases = {q.get("qid", "").split("-")[0] for q in questions}
        for qid, info in outline_index.items():
            if info.get("coarse_type") == "说明文本":
                continue
            if qid not in parsed_bases:
                self._error(
                    "OUTLINE_QUESTION_MISSING",
                    f"大纲题目 {qid} 在详细工作表中缺失，未解析出对应题目。",
                    {"sheet": "大纲", "cell": info.get("cell", "")},
                    "manual_fix_required",
                )

    def _make_instruction(self, qid: str, info: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "qid": qid,
            "section_id": SECTION_IDS.get(qid, "intro"),
            "type": TYPE_INSTRUCTION,
            "text": info.get("text") or "",
            "respondent_condition": {"raw": "所有人", "parsed": {"operator": "all"}},
            "routing_rules": [],
            "quota_key": None,
            "evidence": {"sheet": "大纲", "cell": info.get("cell", "A3")},
        }

    def _parse_detail_sheet(
        self,
        ws,
        sheet_name: str,
        prefix: str,
        outline_index: Dict[str, dict],
    ) -> List[dict]:
        section_id = SECTION_IDS.get(prefix, prefix.lower())
        questions: List[dict] = []
        current: Optional[Dict[str, Any]] = None
        current_sub: Optional[Dict[str, Any]] = None
        current_group: Optional[str] = None
        # S7-1 / S7-2 共用选项：共享选项同时挂到这两个题上。
        split_targets: List[Dict[str, Any]] = []

        for row_index, row in self._data_rows(ws):
            a = _cell(row, 0)
            b = _cell(row, 1)
            c = _cell(row, 2)
            d = _cell(row, 3)

            # 1) 题号（含子题 / 拆分 / 管道）
            if b and _QID_RE.fullmatch(b):
                if "-" in b:
                    if a:
                        # 拆分配额题（S7-1）或管道题（C4-1）：A 列为答题者条件
                        question = self._make_question(
                            b, section_id, a, c, d, outline_index, sheet_name, row_index
                        )
                        questions.append(question)
                        current = question
                        current_sub = None
                        current_group = None
                        if question["type"] == TYPE_PIPED:
                            split_targets = []
                        elif split_targets:
                            split_targets.append(question)
                        else:
                            split_targets = [question]
                    else:
                        # 矩阵子题（B3-1 / B4-1）
                        current_sub = self._make_subquestion(b, c, sheet_name, row_index)
                        if current is not None:
                            current.setdefault("sub_questions", []).append(current_sub)
                else:
                    question = self._make_question(
                        b, section_id, a, c, d, outline_index, sheet_name, row_index
                    )
                    questions.append(question)
                    current = question
                    current_sub = None
                    current_group = None
                    split_targets = []
                continue

            # 2) 数字选项编码
            if b and _OPTION_CODE_RE.fullmatch(b):
                if a:
                    current_group = a  # 线上渠道 / 线下渠道 等选项分组
                # 98/99 为“其他/排他”项，不属于任何分组。
                effective_group = None if b in {"98", "99"} else current_group
                option = self._make_option(b, c, d, effective_group, sheet_name, row_index)
                self._attach_option(current, current_sub, split_targets, option, row_index)
                continue

            # 3) 占位文本（S8 城市列表占位符）
            if b and "插入" in b:
                if current is not None:
                    current["placeholder"] = {"text": b, "cell": _coord("B", row_index)}
                    self._info(
                        "CITY_LIST_PLACEHOLDER",
                        f"{current['qid']} 原题为城市列表占位符，城市列表将从配额表回填。",
                        {"sheet": sheet_name, "cell": _coord("B", row_index)},
                        "merged_from_quota",
                    )
                continue

            # 4) 缺编码选项（S9 <25岁：B 为空、C 有文字、D 有说明）
            if not b and c and d and current is not None:
                option = self._make_option(None, c, d, current_group, sheet_name, row_index)
                self._attach_option(current, current_sub, split_targets, option, row_index)
                self._warn(
                    "MISSING_OPTION_CODE",
                    f"选项“{c}”缺少原始编码，已生成内部 option_id，未修改原问卷。",
                    {"sheet": sheet_name, "cell": _coord("B", row_index)},
                    "internal_id_assigned",
                )
                continue

        return questions

    def _data_rows(self, ws) -> List[Tuple[int, tuple]]:
        """定位表头行（B 列为“题号及编码”），返回其后的数据行（带行号）。"""
        header_row = None
        for row_index, row in enumerate(ws.iter_rows(min_row=1, values_only=True), start=1):
            if _cell(row, 1) == "题号及编码":
                header_row = row_index
                break
        if header_row is None:
            return []
        result = []
        for row_index, row in enumerate(
            ws.iter_rows(min_row=header_row + 1, values_only=True), start=header_row + 1
        ):
            if any(_strip(v) for v in row):
                result.append((row_index, row))
        return result

    def _make_question(
        self,
        qid: str,
        section_id: str,
        condition_raw: Optional[str],
        text: Optional[str],
        note: Optional[str],
        outline_index: Dict[str, dict],
        sheet_name: str,
        row_index: int,
    ) -> Dict[str, Any]:
        base_qid = qid.split("-")[0]
        coarse = outline_index.get(base_qid, {})
        coarse_type = coarse.get("coarse_type")
        has_sub = qid in {"B3", "B4"}
        qtype = determine_type(qid, text or "", note, coarse_type, has_sub)

        question: Dict[str, Any] = {
            "qid": qid,
            "section_id": section_id,
            "type": qtype,
            "text": text or "",
            "respondent_condition": parse_respondent_condition(condition_raw),
            "routing_rules": [],
            "quota_key": None,
            "evidence": {"sheet": sheet_name, "cell": _coord("B", row_index)},
            "_terminations": [],
        }

        max_sel = parse_max_selections(note)
        if max_sel is not None:
            question["max_selections"] = max_sel
        if "随机" in (note or ""):
            question["option_ordering"] = {"mode": "randomized", "fixed_bottom_codes": []}

        if qtype == TYPE_MATRIX_SCALE:
            scale = parse_scale(text)
            if scale:
                question["scale"] = scale
        if qtype == TYPE_PIPED:
            question["pipe"] = self._make_pipe(text, condition_raw)
        if qid in {"S7-1", "S7-2"}:
            question["quota_key"] = "S7"
        # 保留大纲原文 + 证据（双来源），并对时间 / 价格等实质差异标记冲突。
        # 管道题（C4-1）是大纲题的追问，无对应大纲题干，跳过双来源比对。
        if qtype != TYPE_PIPED and coarse:
            question["outline"] = {
                "text": coarse.get("text"),
                "note": coarse.get("note"),
                "coarse_type": coarse_type,
                "evidence": {"sheet": "大纲", "cell": coarse.get("cell", "")},
            }
            if _is_substantive_conflict(coarse.get("text"), text):
                question["outline"]["conflict"] = True
                self._warn(
                    "SOURCE_CONFLICT",
                    f"{qid} 大纲与详表题干存在实质差异（时间/价格等），以详表为准，请人工确认。",
                    {"sheet": sheet_name, "cell": _coord("B", row_index)},
                    "detail_sheet_priority_confirm",
                )
        return question

    @staticmethod
    def _make_pipe(text: Optional[str], condition_raw: Optional[str]) -> Dict[str, Any]:
        """从题干占位符与显示条件推导管道结构。"""
        text = text or ""
        placeholder_m = re.search(r"【[^】]+】", text)
        placeholder = placeholder_m.group(0) if placeholder_m else ""
        source_m = re.search(r"插入\s*([STABCD]\d+)\s*选中", placeholder)
        source = source_m.group(1) if source_m else None
        exclude: List[str] = []
        cond_m = re.search(r"([STABCD]\d+)\s*≠\s*(\d+)", (condition_raw or ""))
        if cond_m:
            exclude.append(cond_m.group(2))
        return {
            "from": source,
            "mode": "for_each_selected",
            "placeholder": placeholder,
            "exclude_codes": exclude,
        }

    def _make_subquestion(self, code: str, text: Optional[str], sheet_name: str, row_index: int) -> Dict[str, Any]:
        return {
            "code": code,
            "text": text or None,
            "options": [],
            "evidence": {"sheet": sheet_name, "cell": _coord("B", row_index)},
        }

    def _make_option(
        self,
        code: Optional[str],
        text: Optional[str],
        note: Optional[str],
        group: Optional[str],
        sheet_name: str,
        row_index: int,
    ) -> Dict[str, Any]:
        option: Dict[str, Any] = {
            "code": code,
            "text": text or "",
            "attr": parse_option_attr(note, text),
            "evidence": {"sheet": sheet_name, "cell": _coord("B", row_index)},
            "_termination": _termination_kind(note),
        }
        if group:
            option["group"] = group
        return option

    def _attach_option(
        self,
        current: Optional[Dict[str, Any]],
        current_sub: Optional[Dict[str, Any]],
        split_targets: List[Dict[str, Any]],
        option: Dict[str, Any],
        row_index: int,
    ) -> None:
        """将选项挂到当前子题 / 当前题（或拆分题的共享选项列表），并回填 option_id。"""
        targets: List[Dict[str, Any]] = []
        if split_targets:
            targets = list(split_targets)
        elif current_sub is not None:
            targets = [current_sub]
        elif current is not None:
            targets = [current]

        for target in targets:
            qid = target.get("qid") or target.get("code")
            if target.get("type") == TYPE_MATRIX_SCALE:
                # 矩阵量表：选项行其实是量表条目。
                target.setdefault("rows", []).append(
                    {
                        "code": option["code"],
                        "text": option["text"],
                        "evidence": option["evidence"],
                    }
                )
                continue
            owned = dict(option)
            owned.pop("_termination", None)
            owned["option_id"] = _option_id(qid, option["code"], row_index)
            target.setdefault("options", []).append(owned)
            if option.get("_termination"):
                target.setdefault("_terminations", []).append(
                    {
                        "kind": option["_termination"],
                        "code": option["code"],
                        "option_id": owned["option_id"],
                    }
                )

    # -- 城市回填 ---------------------------------------------------------- #
    def _merge_city_options(self, questions: List[dict], cities: Dict[str, Any]) -> None:
        tiers = cities.get("tiers", [])
        if not tiers:
            return
        for question in questions:
            if question.get("qid") != "S8":
                continue
            question["options_source"] = "quota_city_list"
            question["merge_status"] = "resolved"
            placeholder = question.get("placeholder", {})
            placeholder_sheet = question.get("evidence", {}).get("sheet", "")
            evidence_refs = [
                {"sheet": placeholder_sheet, "cell": placeholder.get("cell", ""), "role": "placeholder"},
            ]
            for tier_entry in tiers:
                tier_evidence = tier_entry.get("evidence", {"sheet": "配额表", "cell": ""})
                evidence_refs.append(
                    {
                        "sheet": tier_evidence.get("sheet", "配额表"),
                        "cell": tier_evidence.get("cell", ""),
                        "role": "options_source",
                    }
                )
                for city in tier_entry.get("cities", []):
                    question.setdefault("options", []).append(
                        {
                            "option_id": f"S8_{city}",
                            "code": None,
                            "text": city,
                            "tier": tier_entry.get("tier"),
                            "attr": {"fixed_bottom": False, "exclusive": False, "open_end": False},
                            "evidence": tier_evidence,
                        }
                    )
            question["evidence_refs"] = evidence_refs
            break

    # -- 最终化 ------------------------------------------------------------ #
    def _finalize_questions(self, questions: List[dict]) -> None:
        for question in questions:
            self._finalize_terminations(question)
            self._finalize_ordering(question)
            self._detect_code_gaps(question)
            question.pop("_terminations", None)

    def _detect_code_gaps(self, question: Dict[str, Any]) -> None:
        """检测选项编码缺号（如 A2 缺 4、A4 从 2 开始），只记录、不补编。"""
        qid = question.get("qid")
        for sub in question.get("sub_questions", []):
            self._check_code_gaps(sub.get("code") or qid, sub.get("options", []), sub.get("evidence", {}))
        self._check_code_gaps(qid, question.get("options", []), question.get("evidence", {}))

    def _check_code_gaps(self, scope_id: str, options: List[dict], evidence: Dict[str, Any]) -> None:
        codes: List[int] = []
        for opt in options:
            code = opt.get("code")
            if code is not None and re.fullmatch(r"\d+", str(code)) and int(code) < 90:
                codes.append(int(code))
        if not codes:
            return
        missing = sorted(set(range(1, max(codes) + 1)) - set(codes))
        if missing:
            sheet = evidence.get("sheet", "")
            cell = evidence.get("cell") or evidence.get("header_cell", "")
            self._info(
                "CODE_SEQUENCE_GAP",
                f"{scope_id} 选项编码缺号：{missing}（原样保留，未补编）。",
                {"sheet": sheet, "cell": cell},
                "preserved_as_is",
            )

    @staticmethod
    def _finalize_terminations(question: Dict[str, Any]) -> None:
        terminations = question.get("_terminations", [])
        selected = [t for t in terminations if t["kind"] == "selected"]
        not_selected = [t for t in terminations if t["kind"] == "not_selected"]
        rules: List[Dict[str, Any]] = []
        for t in selected:
            when: Dict[str, Any] = {"operator": "selected"}
            if t["code"] is not None:
                when["option_codes"] = [t["code"]]
            else:
                when["option_ids"] = [t["option_id"]]
            rules.append({"when": when, "action": "terminate"})
        if not_selected:
            when = {"operator": "none_selected"}
            codes = [t["code"] for t in not_selected if t["code"] is not None]
            ids = [t["option_id"] for t in not_selected if t["code"] is None]
            if codes:
                when["option_codes"] = codes
            if ids:
                when["option_ids"] = ids
            rules.append({"when": when, "action": "terminate"})
        if rules:
            question["routing_rules"] = rules

    @staticmethod
    def _finalize_ordering(question: Dict[str, Any]) -> None:
        ordering = question.get("option_ordering")
        if not ordering:
            return
        fixed_codes = []
        for opt in question.get("options", []):
            if opt.get("attr", {}).get("fixed_bottom") and opt.get("code") is not None:
                fixed_codes.append(opt["code"])
        if fixed_codes:
            ordering["fixed_bottom_codes"] = fixed_codes

    # -- 配额 -------------------------------------------------------------- #
    def _parse_quota(self, ws) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        design_sample_size = self._parse_total_sample_size(ws)
        dimensions: List[Dict[str, Any]] = []
        current_dim: Optional[Dict[str, Any]] = None
        current_bucket: Optional[Dict[str, Any]] = None

        for row_index, row in enumerate(ws.iter_rows(min_row=1, values_only=True), start=1):
            a = _cell(row, 0)
            b_raw = row[1] if len(row) > 1 else None
            b = _strip(b_raw)
            c = _cell(row, 2)
            d = _cell(row, 3)

            if b == "Quota":
                key, tolerance_value, tolerance_raw = self._parse_dimension_header(a)
                current_dim = {
                    "key": key,
                    "type": None,
                    "soft_quota": tolerance_value is not None,
                    "soft_quota_value": tolerance_value,
                    "soft_quota_raw": tolerance_raw,
                    "buckets": [],
                    "_total": None,
                    "evidence": {"sheet": "配额表", "cell": _coord("A", row_index)},
                }
                dimensions.append(current_dim)
                current_bucket = None
                continue

            if a is None:
                # 交叉配额的续行：仅 C 列有额外判断逻辑。
                if current_dim is not None and current_bucket is not None and c:
                    current_bucket.setdefault("_conditions", []).append(c)
                continue

            if a == "Total":
                if current_dim is not None:
                    current_dim["_total"] = b_raw
                current_bucket = None
                continue

            # 普通 bucket 行：A=名称，B=配额值，C=判断逻辑，D=备注。
            if current_dim is not None and b is not None:
                current_bucket = {
                    "name": a,
                    "quota": b_raw if isinstance(b_raw, (int, float)) and not isinstance(b_raw, bool) else b,
                    "_conditions": [c] if c else [],
                    "_condition_cell": _coord("C", row_index),
                    "evidence": {"sheet": "配额表", "cell": _coord("A", row_index)},
                }
                if d:
                    current_bucket["note"] = d
                current_dim["buckets"].append(current_bucket)

        cities = self._build_cities(dimensions)
        self._finalize_dimensions(dimensions)
        quota = {
            "design_sample_size": design_sample_size,
            "simulation_sample_size": None,
            "quota_scaling_method": None,
            "tolerance": self._derive_tolerance(dimensions),
            "dimensions": dimensions,
        }
        return quota, cities

    def _derive_tolerance(self, dimensions: List[Dict[str, Any]]) -> Dict[str, Any]:
        """从各维度 Soft Quota 头解析容差；不一致时告警，取首个值。"""
        values: List[float] = []
        raws: List[str] = []
        for dim in dimensions:
            if dim.get("soft_quota_value") is not None:
                values.append(dim["soft_quota_value"])
                raws.append(dim.get("soft_quota_raw") or "")
        if not values:
            return {"mode": "upper_only", "value": None, "raw": None}
        if len(set(values)) > 1:
            self._warn(
                "TOLERANCE_CONFLICT",
                f"各维度 Soft Quota 容差不一致：{sorted(set(values))}，取首个值。",
                {"sheet": "配额表", "cell": ""},
                "manual_fix_required",
            )
        return {"mode": "upper_only", "value": values[0], "raw": raws[0]}

    @staticmethod
    def _parse_total_sample_size(ws) -> Optional[int]:
        title = _strip(ws.cell(row=1, column=1).value)
        if not title:
            return None
        m = re.search(r"[Nn]\s*=\s*([\d,]+)", title)
        if not m:
            return None
        return int(m.group(1).replace(",", ""))

    @staticmethod
    def _parse_dimension_header(a: Optional[str]) -> Tuple[str, Optional[float], Optional[str]]:
        text = a or ""
        m = re.match(r"^([STABCD]\d+)", text)
        key = m.group(1) if m else text
        tol_m = re.search(r"Soft Quota\s*[:：]\s*\(([+-]?\d+(?:\.\d+)?)%\)", text)
        if tol_m:
            return key, float(tol_m.group(1)) / 100.0, tol_m.group(0)
        return key, None, None

    def _build_cities(self, dimensions: List[Dict[str, Any]]) -> Dict[str, Any]:
        tiers: List[Dict[str, Any]] = []
        s8_evidence: Dict[str, str] = {"sheet": "配额表", "cell": ""}
        for dim in dimensions:
            if dim.get("key") != "S8":
                continue
            s8_evidence = dim.get("evidence", s8_evidence)
            for bucket in dim.get("buckets", []):
                parsed = parse_quota_condition(bucket["_conditions"][0]) if bucket.get("_conditions") else None
                city_list = parsed.get("value", []) if parsed and parsed.get("operator") == "in" else []
                tiers.append(
                    {
                        "tier": bucket["name"],
                        "cities": city_list,
                        "evidence": {"sheet": "配额表", "cell": bucket.get("_condition_cell", "")},
                    }
                )
        return {
            "source": "配额表",
            "evidence": s8_evidence,
            "tiers": tiers,
        }

    def _finalize_dimensions(self, dimensions: List[Dict[str, Any]]) -> None:
        for dim in dimensions:
            dim_type = self._dimension_type(dim)
            dim["type"] = dim_type
            for bucket in dim.get("buckets", []):
                conditions = bucket.pop("_conditions", [])
                bucket.pop("_condition_cell", None)
                if dim_type == "cross" or len(conditions) > 1:
                    bucket["rules"] = [
                        {"raw": c, "parsed": parse_quota_condition(c)} for c in conditions
                    ]
                elif len(conditions) == 1:
                    bucket["condition"] = {
                        "raw": conditions[0],
                        "parsed": parse_quota_condition(conditions[0]),
                    }
            self._check_quota_sum(dim)
            dim.pop("_total", None)

    def _check_quota_sum(self, dim: Dict[str, Any]) -> None:
        """比例型（marginal）维度分项合计应与 Total 一致，否则告警、保留原值。"""
        if dim.get("type") != "marginal":
            return
        total = dim.get("_total")
        if not isinstance(total, (int, float)) or isinstance(total, bool):
            return
        buckets = dim.get("buckets", [])
        if not buckets:
            return
        numeric = [
            b["quota"]
            for b in buckets
            if isinstance(b.get("quota"), (int, float)) and not isinstance(b.get("quota"), bool)
        ]
        if len(numeric) != len(buckets):
            return
        total_sum = round(sum(numeric), 6)
        total_val = round(float(total), 6)
        if abs(total_sum - total_val) > 1e-6:
            self._warn(
                "QUOTA_SUM_MISMATCH",
                f"{dim['key']} 分项配额合计 {total_sum} 与 Total {total_val} 不一致（保留原值，未归一化）。",
                dim.get("evidence", {"sheet": "配额表", "cell": ""}),
                "preserved_as_is",
            )

    @staticmethod
    def _dimension_type(dim: Dict[str, Any]) -> str:
        buckets = dim.get("buckets", [])
        if any(len(b.get("_conditions", [])) > 1 for b in buckets):
            return "cross"
        if buckets and all(isinstance(b.get("quota"), str) for b in buckets):
            return "minimum"
        return "marginal"


def parse_survey(file_path: str) -> Dict[str, Any]:
    """便捷入口：解析益普索问卷文件。"""
    return SurveyParser().parse(file_path)


_SCHEMA_PATH = Path(__file__).with_name("questionnaire.schema.json")


def _load_schema() -> Dict[str, Any]:
    import json

    with _SCHEMA_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


def validate_questionnaire(questionnaire: Dict[str, Any]) -> List[Dict[str, Any]]:
    """校验解析产物的结构（JSON Schema）与引用完整性，返回问题列表。

    空列表表示通过。``scope == "schema"`` 捕获按题型缺失必填字段等结构错误；
    ``scope == "reference"`` 捕获管道来源 / 条件题号等跨对象引用错误。
    """
    import jsonschema

    issues: List[Dict[str, Any]] = []
    for err in jsonschema.Draft7Validator(_load_schema()).iter_errors(questionnaire):
        issues.append(
            {
                "scope": "schema",
                "path": "/".join(str(p) for p in err.path),
                "message": err.message,
            }
        )
    issues.extend(_check_references(questionnaire))
    return issues


def _iter_conditions(parsed: Dict[str, Any]) -> List[Dict[str, Any]]:
    """扁平化配额条件的 parsed 结构（单条件或 and 组合）。"""
    if parsed.get("operator") == "and":
        return parsed.get("conditions", [])
    if parsed.get("qid"):
        return [parsed]
    return []


def _check_references(questionnaire: Dict[str, Any]) -> List[Dict[str, Any]]:
    """检查题目 / 条件 / 管道等对题号的引用是否指向存在的题目。"""
    questions = questionnaire.get("questions", [])
    qids = {q.get("qid") for q in questions}
    # 拆分题（S7-1/S7-2）共用配额维度 S7，其 quota_key 也是合法引用目标。
    quota_keys = {q.get("quota_key") for q in questions if q.get("quota_key")}
    valid_refs = qids | quota_keys
    issues: List[Dict[str, Any]] = []

    def _check_qid(ref: str, location: str) -> None:
        if ref and ref not in valid_refs:
            issues.append(
                {"scope": "reference", "path": location, "message": f"引用的题号不存在: {ref}"}
            )

    for q in questions:
        qid = q.get("qid", "?")
        pipe_from = (q.get("pipe") or {}).get("from")
        if pipe_from:
            _check_qid(pipe_from, f"questions/{qid}/pipe/from")
        cond = (q.get("respondent_condition") or {}).get("parsed") or {}
        if cond.get("qid"):
            _check_qid(cond["qid"], f"questions/{qid}/respondent_condition")

    for dim in questionnaire.get("quota", {}).get("dimensions", []):
        dim_key = dim.get("key", "?")
        for b_idx, bucket in enumerate(dim.get("buckets", [])):
            entries = bucket.get("rules") or ([bucket["condition"]] if bucket.get("condition") else [])
            for r_idx, entry in enumerate(entries):
                for cond in _iter_conditions(entry.get("parsed") or {}):
                    if cond.get("qid"):
                        _check_qid(cond["qid"], f"quota/{dim_key}/{b_idx}/{r_idx}")

    return issues
