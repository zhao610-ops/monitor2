"""第一步验收测试：数据结构 / 来源注册表 / Schema 2.0 / 旧版适配器。

覆盖验收标准：
- 序列化、反序列化不丢信息；
- 同名文件、重复来源、来源缺失、来源歧义；
- 旧版转换保留题干、编码、选项、规则及配额；
- unresolved 草稿可保存但不可执行。
"""

from pathlib import Path

import pytest

from app.utils.document_model import (
    Document,
    DocumentBlock,
    DocumentBundle,
    SourceEntry,
    validate_location,
)
from app.utils.market_context import ContextItem, MarketContext, SimulationAssumption
from app.utils.questionnaire_v2 import (
    QuestionnaireV2,
    QuestionV2,
    UnresolvedV2,
    adapt_legacy_questionnaire,
    validate_questionnaire_v2,
)
from app.utils.survey_parser import parse_survey

FIXTURE = (
    Path(__file__).parent
    / "fixtures"
    / "【益普索】凯迪仕智能门锁问卷-20260708V2(1).xlsx"
)


@pytest.fixture(scope="module")
def v1():
    return parse_survey(str(FIXTURE))


# --------------------------------------------------------------------------- #
# 数据结构：序列化 / 反序列化不丢信息
# --------------------------------------------------------------------------- #
def test_source_entry_roundtrip():
    e = SourceEntry(
        source_id="f1.cell.00042",
        file_index=1,
        file_name="a.xlsx",
        kind="cell",
        location={"sheet": "S-用户画像", "cell": "B4"},
        raw_text="近 3 个月",
    )
    dumped = e.model_dump(mode="json")
    assert SourceEntry.model_validate(dumped) == e


def test_document_bundle_roundtrip():
    doc = Document(
        doc_id="d1",
        file_name="a.xlsx",
        format="xlsx",
        blocks=[
            DocumentBlock(
                block_id="b1",
                kind="table",
                rows=[["A", "B"], ["1", "2"]],
                cell_sources=[["s1", "s2"], ["s3", "s4"]],
            )
        ],
        registry={
            "s1": SourceEntry(source_id="s1", file_index=1, file_name="a.xlsx",
                              kind="cell", location={"sheet": "S", "cell": "A1"}),
        },
    )
    bundle = DocumentBundle.from_documents([doc])
    dumped = bundle.model_dump(mode="json")
    loaded = DocumentBundle.model_validate(dumped)
    assert loaded.model_dump(mode="json") == dumped


def test_questionnaire_v2_roundtrip():
    q = QuestionnaireV2(
        questions=[
            QuestionV2(qid="S1", type="single_choice", text="x"),
            QuestionV2(qid="X1", type="unresolved",
                       unresolved=UnresolvedV2(reason="无法识别题型", raw="原文")),
        ],
    )
    dumped = q.model_dump(by_alias=True, mode="json")
    loaded = QuestionnaireV2.model_validate(dumped)
    assert loaded.model_dump(by_alias=True, mode="json") == dumped


# --------------------------------------------------------------------------- #
# 来源注册表：重复 / 同形 / 位置类型
# --------------------------------------------------------------------------- #
def test_merge_rejects_duplicate_source_id():
    e1 = SourceEntry(source_id="f1.cell.00001", file_index=1, file_name="a.xlsx",
                     kind="cell", location={"sheet": "S", "cell": "A1"})
    e2 = SourceEntry(source_id="f1.cell.00001", file_index=2, file_name="b.xlsx",
                     kind="cell", location={"sheet": "S", "cell": "A1"})
    d1 = Document(doc_id="d1", file_name="a.xlsx", format="xlsx", registry={"f1.cell.00001": e1})
    d2 = Document(doc_id="d2", file_name="b.xlsx", format="xlsx", registry={"f1.cell.00001": e2})
    with pytest.raises(ValueError, match="重复 source_id"):
        DocumentBundle.from_documents([d1, d2])


def test_block_cell_sources_shape_mismatch_rejected():
    with pytest.raises(ValueError, match="同形|不一致"):
        DocumentBlock(
            block_id="b", kind="table",
            rows=[["A", "B"]],
            cell_sources=[["only-one"]],
        )


def test_validate_location_kinds():
    assert validate_location("line", {"line": 3}) == []
    assert validate_location("char_range", {"char_range": [0, 10]}) == []
    assert validate_location("line", {}) != []
    assert validate_location("char_range", {"line": 1}) != []


def test_check_references_returns_missing():
    doc = Document(
        doc_id="d1", file_name="a.xlsx", format="xlsx",
        blocks=[DocumentBlock(block_id="b1", kind="paragraph", source_refs=["ghost"])],
    )
    bundle = DocumentBundle.from_documents([doc])
    missing = bundle.check_references()
    assert any(m["source_id"] == "ghost" for m in missing)


# --------------------------------------------------------------------------- #
# 旧版适配器：语义保留 + 来源解析
# --------------------------------------------------------------------------- #
def _collect_cells(obj):
    """递归收集所有同时带 sheet 与 cell 的对象。"""
    cells = set()
    if isinstance(obj, dict):
        if "sheet" in obj and "cell" in obj and obj["sheet"] is not None and obj["cell"] is not None:
            cells.add((obj["sheet"], obj["cell"]))
        for v in obj.values():
            cells |= _collect_cells(v)
    elif isinstance(obj, list):
        for v in obj:
            cells |= _collect_cells(v)
    return cells


def _build_bundle(old, file_name="fixture.xlsx", file_index=1):
    cells = _collect_cells(old)
    # 占位符跟随题目所在详表，不跟随章节索引所在大纲。
    for q in old.get("questions", []):
        ph = q.get("placeholder") or {}
        if ph.get("cell") is not None:
            cells.add((q.get("evidence", {}).get("sheet"), ph.get("cell")))
    cells |= {(s.get("source_sheet"), s.get("header_cell")) for s in old.get("sections", [])}

    registry = {}
    for i, (sheet, cell) in enumerate(sorted(cells, key=str), start=1):
        sid = f"f{file_index}.cell.{i:05d}"
        registry[sid] = SourceEntry(
            source_id=sid, file_index=file_index, file_name=file_name,
            kind="cell", location={"sheet": sheet, "cell": cell},
            raw_text=f"{sheet}!{cell}",
        )
    doc = Document(doc_id=f"d{file_index}", file_name=file_name, format="xlsx", registry=registry)
    return DocumentBundle.from_documents([doc])


def _qmap(v2):
    return {q.qid: q for q in v2.questions}


def test_adapt_legacy_preserves_semantics(v1):
    bundle = _build_bundle(v1, file_name=v1["meta"]["source_file"])
    v2 = adapt_legacy_questionnaire(v1, bundle)

    assert len(v2.questions) == len(v1["questions"])
    for old_q in v1["questions"]:
        new_q = _qmap(v2)[old_q["qid"]]
        assert new_q.type == old_q["type"]
        assert new_q.text == old_q["text"]
        assert [o.code for o in new_q.options] == [o["code"] for o in old_q.get("options", [])]
        assert [o.text for o in new_q.options] == [o["text"] for o in old_q.get("options", [])]

    # 规则与配额逐字段比对
    for old_q in v1["questions"]:
        new_q = _qmap(v2)[old_q["qid"]]
        assert [r.when for r in new_q.routing_rules] == [r["when"] for r in old_q.get("routing_rules", [])]
        assert [r.action for r in new_q.routing_rules] == [r["action"] for r in old_q.get("routing_rules", [])]

    assert v2.quota is not None
    old_dims = {d["key"]: d for d in v1["quota"]["dimensions"]}
    new_dims = {d.key: d for d in v2.quota.dimensions}
    assert set(new_dims) == set(old_dims)
    for key, od in old_dims.items():
        nd = new_dims[key]
        assert nd.type == od["type"]
        assert [b.quota for b in nd.buckets] == [b["quota"] for b in od["buckets"]]
        assert [b.name for b in nd.buckets] == [b["name"] for b in od["buckets"]]


def test_adapt_legacy_resolves_source_refs(v1):
    bundle = _build_bundle(v1, file_name=v1["meta"]["source_file"])
    v2 = adapt_legacy_questionnaire(v1, bundle)

    s1_old = next(q for q in v1["questions"] if q["qid"] == "S1")
    s1_new = _qmap(v2)["S1"]
    assert len(s1_new.source_refs) == 1
    sid = s1_new.source_refs[0]
    assert sid in bundle.registry
    entry = bundle.registry[sid]
    assert entry.location == s1_old["evidence"]


def test_adapt_legacy_preserves_pipe_from_alias(v1):
    bundle = _build_bundle(v1, file_name=v1["meta"]["source_file"])
    v2 = adapt_legacy_questionnaire(v1, bundle)
    c4_1 = _qmap(v2)["C4-1"]
    assert c4_1.pipe.from_ == "C4"
    assert c4_1.model_dump(by_alias=True)["pipe"]["from"] == "C4"


def test_schema_v2_accepts_adapter_output(v1):
    bundle = _build_bundle(v1, file_name=v1["meta"]["source_file"])
    v2 = adapt_legacy_questionnaire(v1, bundle)
    assert validate_questionnaire_v2(v2) == []


# --------------------------------------------------------------------------- #
# 旧版适配器：缺失 / 歧义 / 同名文件
# --------------------------------------------------------------------------- #
def _minimal_v1(source_file, evidence):
    return {
        "meta": {"source_file": source_file, "parser_version": "1.0"},
        "sections": [],
        "questions": [{
            "qid": "S1", "section_id": "S", "type": "single_choice", "text": "x",
            "evidence": evidence,
        }],
        "quota": None,
        "cities": None,
        "parse_quality": {"summary": {}, "issues": [], "notes": []},
    }


def _cell_entry(sid, file_index, file_name, sheet, cell):
    return SourceEntry(source_id=sid, file_index=file_index, file_name=file_name,
                       kind="cell", location={"sheet": sheet, "cell": cell})


def test_adapt_legacy_reports_missing_source(v1):
    bundle = _build_bundle(v1, file_name=v1["meta"]["source_file"])
    # 先适配一次，拿到 S1 的 source_id
    probe = adapt_legacy_questionnaire(v1, bundle)
    s1_sid = _qmap(probe)["S1"].source_refs[0]
    # 从所属文件的注册表中移除 S1 的来源，再重新适配
    del bundle.documents[0].registry[s1_sid]

    v2 = adapt_legacy_questionnaire(v1, bundle)
    s1_new = _qmap(v2)["S1"]
    assert s1_new.source_refs == []
    assert any(i.code == "SOURCE_MISSING" for i in v2.parse_quality.issues)


def test_adapt_legacy_reports_missing_owner_file():
    old = _minimal_v1("nope.xlsx", {"sheet": "S", "cell": "A1"})
    doc = Document(doc_id="d1", file_name="other.xlsx", format="xlsx",
                   registry={"s": _cell_entry("s", 1, "other.xlsx", "S", "A1")})
    bundle = DocumentBundle.from_documents([doc])
    v2 = adapt_legacy_questionnaire(old, bundle)
    assert v2.questions[0].source_refs == []
    assert any(i.code == "OWNER_FILE_MISSING" for i in v2.parse_quality.issues)


def test_adapt_legacy_reports_ambiguous_owner_file():
    old = _minimal_v1("dup.xlsx", {"sheet": "S", "cell": "A1"})
    d1 = Document(doc_id="d1", file_name="dup.xlsx", format="xlsx",
                  registry={"s1": _cell_entry("s1", 1, "dup.xlsx", "S", "A1")})
    d2 = Document(doc_id="d2", file_name="dup.xlsx", format="xlsx",
                  registry={"s2": _cell_entry("s2", 2, "dup.xlsx", "S", "A1")})
    bundle = DocumentBundle.from_documents([d1, d2])
    v2 = adapt_legacy_questionnaire(old, bundle)
    assert v2.questions[0].source_refs == []
    assert any(i.code == "OWNER_FILE_AMBIGUOUS" for i in v2.parse_quality.issues)


def test_same_named_sheet_resolves_to_owner_file():
    old = _minimal_v1("a.xlsx", {"sheet": "S-用户画像", "cell": "B4"})
    d1 = Document(doc_id="d1", file_name="a.xlsx", format="xlsx",
                  registry={"f1.cell.00001": _cell_entry("f1.cell.00001", 1, "a.xlsx", "S-用户画像", "B4")})
    d2 = Document(doc_id="d2", file_name="b.xlsx", format="xlsx",
                  registry={"f2.cell.00001": _cell_entry("f2.cell.00001", 2, "b.xlsx", "S-用户画像", "B4")})
    bundle = DocumentBundle.from_documents([d1, d2])
    v2 = adapt_legacy_questionnaire(old, bundle)
    assert v2.questions[0].source_refs == ["f1.cell.00001"]


# --------------------------------------------------------------------------- #
# unresolved 草稿可保存但不可执行
# --------------------------------------------------------------------------- #
def test_unresolved_draft_saves_but_not_executable():
    q = QuestionnaireV2(questions=[
        QuestionV2(qid="X1", type="unresolved",
                   unresolved=UnresolvedV2(reason="无法识别题型", raw="原文")),
    ])
    # 可保存（结构合法）
    assert validate_questionnaire_v2(q) == []
    assert QuestionnaireV2.model_validate(q.model_dump(by_alias=True, mode="json")) is not None
    # 但不可执行
    assert q.is_executable() is False


def test_unverified_questionnaire_is_not_executable():
    q = QuestionnaireV2(questions=[QuestionV2(qid="S1", type="single_choice", text="x")])
    assert q.is_executable() is False


# --------------------------------------------------------------------------- #
# 市场上下文数据结构命名
# --------------------------------------------------------------------------- #
def test_market_context_source_type_naming():
    item = ContextItem(
        item_id="i1",
        content="问卷测试门锁续航",
        source_type="provided",
        nature="feature_tested",
        confidence=0.9,
    )
    assert item.source_type == "provided"
    assert item.confidence == 0.9
    mc = MarketContext(provided=[item], inferred=[
        ContextItem(item_id="i2", content="消费者普遍关注续航",
                    source_type="inferred", basis=["inferred:i1"], nature="painpoint_prevalent"),
    ])
    dumped = mc.model_dump(mode="json")
    assert MarketContext.model_validate(dumped) == mc
    assert dumped["inferred"][0]["basis"] == ["inferred:i1"]


def test_simulation_assumption_roundtrip():
    a = SimulationAssumption(name="初始品牌接触率", value=0.3, scope="画像层",
                             seed=42, rule_version="v1")
    assert SimulationAssumption.model_validate(a.model_dump(mode="json")) == a
