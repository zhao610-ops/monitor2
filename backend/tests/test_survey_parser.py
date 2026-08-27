"""survey_parser 的基线测试。

以当前益普索问卷（凯迪仕智能门锁）作为基准样例，验证解析器对
多 Sheet、矩阵题、条件题、管道题与交叉配额等结构的解析是否忠实。
"""

import copy
import os
import tempfile
from pathlib import Path

import openpyxl
import pytest

from app.utils.survey_parser import SurveyParser, parse_survey, validate_questionnaire

FIXTURE = (
    Path(__file__).parent
    / "fixtures"
    / "【益普索】凯迪仕智能门锁问卷-20260708V2(1).xlsx"
)


@pytest.fixture(scope="module")
def questionnaire():
    return parse_survey(str(FIXTURE))


@pytest.fixture(scope="module")
def questions(questionnaire):
    return {q["qid"]: q for q in questionnaire["questions"]}


def test_seven_sheets_recognized(questionnaire):
    assert questionnaire["meta"]["sheets"] == [
        "大纲",
        "S-用户画像",
        "A-决策逻辑",
        "B-续航模块",
        "C-AI模块",
        "D-防水静音模块",
        "配额表",
    ]


def test_six_sections(questionnaire):
    refs = [s["section_ref"] for s in questionnaire["sections"]]
    assert refs == ["T0", "S", "A", "B", "C", "D"]


def test_question_count(questionnaire):
    assert len(questionnaire["questions"]) == 41


def test_a2_code_gap_preserved(questions):
    # A2 选项编码缺号（缺 4），必须原样保留，不得补编或重排。
    codes = [o["code"] for o in questions["A2"]["options"]]
    assert codes == ["1", "2", "3", "5", "6"]


def test_a4_starts_at_code_two(questions):
    # A4 选项从编码 2 开始（缺 1），必须原样保留。
    codes = [o["code"] for o in questions["A4"]["options"]]
    assert codes == ["2", "3", "4", "5"]


def test_b2_is_matrix_scale(questions):
    q = questions["B2"]
    assert q["type"] == "matrix_scale"
    assert len(q["rows"]) == 6
    assert q["scale"] == {
        "min": 1,
        "max": 5,
        "min_label": "完全不困扰",
        "max_label": "非常困扰",
    }


def test_b3_is_matrix_single_with_three_subquestions(questions):
    q = questions["B3"]
    assert q["type"] == "matrix_single"
    assert [s["code"] for s in q["sub_questions"]] == ["B3-1", "B3-2", "B3-3"]
    assert all(len(s["options"]) == 2 for s in q["sub_questions"])


def test_b4_is_matrix_single_with_four_subquestions(questions):
    q = questions["B4"]
    assert q["type"] == "matrix_single"
    assert [s["code"] for s in q["sub_questions"]] == ["B4-1", "B4-2", "B4-3", "B4-4"]
    assert all(len(s["options"]) == 7 for s in q["sub_questions"])
    assert all(s["text"] for s in q["sub_questions"])  # B4 子题带题干


def test_c4_is_multi_rank(questions):
    q = questions["C4"]
    assert q["type"] == "multi_rank"
    assert q["max_selections"] == 3
    assert q["option_ordering"]["mode"] == "randomized"


def test_c4_1_is_piped(questions):
    q = questions["C4-1"]
    assert q["type"] == "piped"
    assert q["pipe"]["from"] == "C4"
    assert q["pipe"]["mode"] == "for_each_selected"
    assert q["pipe"]["exclude_codes"] == ["99"]
    assert q["respondent_condition"]["parsed"]["operator"] == "not_equals"


def test_s7_split_shares_quota_key(questions):
    assert questions["S7-1"]["quota_key"] == "S7"
    assert questions["S7-2"]["quota_key"] == "S7"
    # 两个拆分题共用同一组价格选项。
    assert [o["text"] for o in questions["S7-1"]["options"]] == [
        o["text"] for o in questions["S7-2"]["options"]
    ]


def test_s8_city_list_merged_from_quota(questions):
    q = questions["S8"]
    assert q["options_source"] == "quota_city_list"
    assert q["merge_status"] == "resolved"
    assert len(q["options"]) == 15  # 一线 2 + 新一线 9 + 二线 4
    assert all(o["code"] is None for o in q["options"])
    tiers = {o["tier"] for o in q["options"]}
    assert tiers == {"一线城市", "新一线城市", "二线城市"}


def test_special_codes_98_99_attributes(questions):
    c4_99 = next(o for o in questions["C4"]["options"] if o["code"] == "99")
    assert c4_99["attr"]["exclusive"] is True
    assert c4_99["attr"]["fixed_bottom"] is True

    s13_98 = next(o for o in questions["S13"]["options"] if o["code"] == "98")
    assert s13_98["attr"]["open_end"] is True
    assert s13_98["attr"]["fixed_bottom"] is True
    assert s13_98["attr"]["exclusive"] is False


def test_missing_option_code_not_fabricated(questions):
    # S9 的“<25岁”无编码，code 必须为 null，且生成内部 option_id。
    first = questions["S9"]["options"][0]
    assert first["text"] == "<25岁"
    assert first["code"] is None
    assert first["option_id"] == "S9_row_54"


def test_termination_as_routing_rules(questions):
    # S3 选项 3“暂无购买打算”选中终止。
    assert questions["S3"]["routing_rules"] == [
        {"when": {"operator": "selected", "option_codes": ["3"]}, "action": "terminate"}
    ]
    # S2 选项 1/2 均“没选的终止”，合并为一条 none_selected 规则。
    assert questions["S2"]["routing_rules"] == [
        {"when": {"operator": "none_selected", "option_codes": ["1", "2"]}, "action": "terminate"}
    ]


def test_design_sample_size_vs_simulation_size(questionnaire):
    quota = questionnaire["quota"]
    assert quota["design_sample_size"] == 2000
    assert quota["simulation_sample_size"] is None
    assert quota["quota_scaling_method"] is None


def test_tolerance_is_upper_only(questionnaire):
    assert questionnaire["quota"]["tolerance"] == {
        "mode": "upper_only",
        "value": 0.03,
        "raw": "Soft Quota: (+3%)",
    }


def test_cross_quota_saves_raw_and_parsed(questionnaire):
    dims = {d["key"]: d for d in questionnaire["quota"]["dimensions"]}
    assert dims["S6"]["type"] == "cross"
    bucket = dims["S6"]["buckets"][0]  # 中等收入
    assert bucket["name"] == "中等收入"
    assert len(bucket["rules"]) == 3
    first_rule = bucket["rules"][0]
    assert first_rule["raw"] == "S6=4且S8=上海、深圳"
    assert first_rule["parsed"] == {
        "operator": "and",
        "conditions": [
            {"qid": "S6", "operator": "equals", "value": "4"},
            {"qid": "S8", "operator": "in", "value": ["上海", "深圳"]},
        ],
    }


def test_quota_dimension_types(questionnaire):
    dims = {d["key"]: d for d in questionnaire["quota"]["dimensions"]}
    assert dims["S4"]["type"] == "minimum"
    assert dims["S11"]["type"] == "minimum"
    assert dims["S3"]["type"] == "marginal"
    assert dims["S7"]["type"] == "marginal"
    # S7 配额无 “+3%” 软配额标记。
    assert dims["S7"]["soft_quota"] is False
    assert dims["S3"]["soft_quota"] is True


def test_parse_quality_reports_issues(questionnaire):
    codes = {i["code"] for i in questionnaire["parse_quality"]["issues"]}
    assert "MISSING_OPTION_CODE" in codes
    assert "CITY_LIST_PLACEHOLDER" in codes
    assert "CODE_SEQUENCE_GAP" in codes
    assert questionnaire["parse_quality"]["summary"]["questions_parsed"] == 41


# --------------------------------------------------------------------------- #
# 阶段 A 验收补丁：异常输入与校验
# --------------------------------------------------------------------------- #
def _modified_workbook(mutator) -> str:
    """加载基准 xlsx，应用 mutator(wb)，保存到临时文件并返回路径。"""
    wb = openpyxl.load_workbook(FIXTURE)
    mutator(wb)
    tmp = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
    wb.save(tmp.name)
    tmp.close()
    wb.close()
    return tmp.name


def test_parser_instance_reuse_is_isolated():
    # 同一解析器连续调用两次，问题数不得累积，首次结果也不被污染。
    parser = SurveyParser()
    first = parser.parse(str(FIXTURE))
    second = parser.parse(str(FIXTURE))
    assert len(first["parse_quality"]["issues"]) == len(second["parse_quality"]["issues"])
    assert first["parse_quality"]["summary"]["warnings"] == second["parse_quality"]["summary"]["warnings"]
    assert first["parse_quality"]["summary"]["errors"] == second["parse_quality"]["summary"]["errors"]


def test_missing_detail_sheet_is_blocking_error():
    def remove_a(wb):
        del wb["A-决策逻辑"]

    path = _modified_workbook(remove_a)
    try:
        q = parse_survey(path)
    finally:
        os.unlink(path)

    codes = {i["code"] for i in q["parse_quality"]["issues"]}
    assert "DETAIL_SHEET_MISSING" in codes
    assert "OUTLINE_QUESTION_MISSING" in codes
    assert q["parse_quality"]["summary"]["errors"] >= 1
    assert q["parse_quality"]["summary"]["questions_parsed"] == 36
    assert any(i["severity"] == "error" for i in q["parse_quality"]["issues"])


def test_source_conflict_flagged_and_retained(questions):
    # 实质差异（S1 时间、C4 价格）标记冲突并保留双来源原文。
    assert questions["S1"]["outline"]["conflict"] is True
    assert questions["C4"]["outline"]["conflict"] is True
    assert "近 3 个月" in questions["S1"]["outline"]["text"]
    assert "近 12 个月" in questions["S1"]["text"]
    # 措辞润色（S3 目前 vs 当下）不构成冲突。
    assert "conflict" not in questions["S3"].get("outline", {})
    # 管道追问（C4-1）无对应大纲题干，不做双来源比对。
    assert "outline" not in questions["C4-1"]


def test_tolerance_parsed_not_hardcoded():
    def bump(wb):
        wb["配额表"].cell(row=3, column=1).value = "S3-智能门锁选购状态 Soft Quota: (+5%)"

    path = _modified_workbook(bump)
    try:
        q = parse_survey(path)
    finally:
        os.unlink(path)

    dims = {d["key"]: d for d in q["quota"]["dimensions"]}
    assert dims["S3"]["soft_quota_value"] == 0.05
    assert q["quota"]["tolerance"]["value"] == 0.05
    assert "TOLERANCE_CONFLICT" in {i["code"] for i in q["parse_quality"]["issues"]}


def test_quota_notes_read_from_column_d(questionnaire):
    dims = {d["key"]: d for d in questionnaire["quota"]["dimensions"]}
    assert dims["S4"]["buckets"][0]["note"] == "单一样本量至少30%"
    assert dims["S8"]["buckets"][0]["note"] == "样本量均分"


def test_quota_sum_mismatch_flagged(questionnaire):
    codes = {i["code"] for i in questionnaire["parse_quality"]["issues"]}
    assert "QUOTA_SUM_MISMATCH" in codes
    dims = {d["key"]: d for d in questionnaire["quota"]["dimensions"]}
    # 0.33 * 3 = 0.99，与 Total 1 不一致；原值保留，未归一化。
    assert [b["quota"] for b in dims["S8"]["buckets"]] == [0.33, 0.33, 0.33]


def test_city_evidence_inherits_real_cells(questions):
    s8 = questions["S8"]
    evidence = {o["text"]: o["evidence"]["cell"] for o in s8["options"]}
    assert evidence["上海"] == "C26"
    assert evidence["重庆"] == "C27"
    assert evidence["青岛"] == "C28"
    roles = [r["cell"] for r in s8["evidence_refs"] if r["role"] == "options_source"]
    assert set(roles) == {"C26", "C27", "C28"}


def test_validate_questionnaire_passes_on_real_output(questionnaire):
    assert validate_questionnaire(questionnaire) == []


def test_schema_rejects_missing_matrix_scale(questionnaire):
    doc = copy.deepcopy(questionnaire)
    q = next(q for q in doc["questions"] if q["qid"] == "B2")
    del q["scale"]
    issues = validate_questionnaire(doc)
    assert any(i["scope"] == "schema" and "scale" in i["message"] for i in issues)


def test_schema_rejects_missing_options(questionnaire):
    doc = copy.deepcopy(questionnaire)
    q = next(q for q in doc["questions"] if q["qid"] == "S1")
    del q["options"]
    issues = validate_questionnaire(doc)
    assert any(i["scope"] == "schema" and "options" in i["message"] for i in issues)


def test_reference_check_rejects_unknown_pipe_source(questionnaire):
    doc = copy.deepcopy(questionnaire)
    q = next(q for q in doc["questions"] if q["qid"] == "C4-1")
    q["pipe"]["from"] = "Z99"
    issues = validate_questionnaire(doc)
    assert any(i["scope"] == "reference" and "Z99" in i["message"] for i in issues)
