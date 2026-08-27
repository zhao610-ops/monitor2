"""第二步读取/分类/校验与第一步验收补丁的离线回归。"""
import copy
import socket
from pathlib import Path
from zipfile import ZipFile

import pytest

from app.utils.document_model import Document, DocumentBlock, DocumentBundle, SourceEntry, build_document_index
from app.utils.questionnaire_v2 import QuestionnaireV2, adapt_legacy_questionnaire, validate_questionnaire_v2
from app.utils.readers import read_document, read_documents
from app.utils.readers.base import DocumentReadError, ReaderLimits
from app.services.document_classifier import classify_document
from app.services.questionnaire_validator import QuestionnaireValidator

FIXTURE = Path(__file__).parent / "fixtures" / "【益普索】凯迪仕智能门锁问卷-20260708V2(1).xlsx"


def source(sid, text="原文", *, file_name="a.txt", index=1, location=None, kind="line"):
    return SourceEntry(source_id=sid, file_index=index, file_name=file_name, kind=kind, location=location or {"line": 1}, raw_text=text)


def valid_case():
    registry = {"q": source("q", "S1 请选择品牌"), "a": source("a", "品牌A"), "b": source("b", "品牌B")}
    document = Document(doc_id="f1", file_name="a.txt", format="txt", registry=registry,
        blocks=[DocumentBlock(block_id="f1.b1", kind="paragraph", text="S1 请选择品牌", source_refs=list(registry))])
    bundle = DocumentBundle.from_documents([document])
    q = QuestionnaireV2.model_validate({"sections": [{"id": "S", "source_refs": ["q"]}], "questions": [{
        "qid": "S1", "section_id": "S", "type": "single_choice", "text": "请选择品牌", "source_refs": ["q"],
        "respondent_condition": {"raw": "所有人", "parsed": {"operator": "all"}},
        "options": [{"option_id": "S1_1", "code": "1", "text": "品牌A", "source_refs": ["a"]},
                    {"option_id": "S1_2", "code": "2", "text": "品牌B", "source_refs": ["b"]}],
    }]})
    return q, bundle, build_document_index(bundle)


def report_for(data, bundle=None, index=None):
    if bundle is None:
        _, bundle, index = valid_case()
    return QuestionnaireValidator().validate(data, index, bundle.registry)


def codes(report):
    return {i.code for i in report.structural + report.coverage + report.semantic}


def test_bundle_aggregates_warnings_without_mutating_documents():
    doc = Document(doc_id="f1", file_name="a.pdf", format="pdf_text", warnings=[{"code": "UNRECOGNIZED_IMAGE"}])
    before = doc.model_dump()
    bundle = DocumentBundle.from_documents([doc])
    assert bundle.warnings[0]["code"] == "UNRECOGNIZED_IMAGE"
    assert bundle.warnings[0]["doc_id"] == "f1"
    assert doc.model_dump() == before


def test_registry_rejects_mismatched_keys():
    doc = Document(doc_id="f1", file_name="a.txt", format="txt", registry={"key": source("different")})
    with pytest.raises(ValueError, match="不一致"):
        DocumentBundle.from_documents([doc])


@pytest.mark.parametrize("damage", ["duplicate", "missing_global", "changed_global"])
def test_deserialization_enforces_registry_integrity(damage):
    _, bundle, _ = valid_case()
    data = bundle.model_dump(mode="json")
    if damage == "duplicate":
        other = copy.deepcopy(data["documents"][0])
        other["doc_id"] = "f2"
        data["documents"].append(other)
    elif damage == "missing_global":
        del data["registry"]["q"]
    else:
        data["registry"]["q"]["raw_text"] = "不同内容"
    with pytest.raises(ValueError):
        DocumentBundle.model_validate(data)


def test_placeholder_uses_question_sheet_and_not_outline():
    entries = {
        "section": source("section", file_name="a.xlsx", kind="cell", location={"sheet": "大纲", "cell": "A1"}),
        "q": source("q", file_name="a.xlsx", kind="cell", location={"sheet": "S表", "cell": "B50"}),
        "correct": source("correct", file_name="a.xlsx", kind="cell", location={"sheet": "S表", "cell": "B51"}),
        "wrong": source("wrong", file_name="a.xlsx", kind="cell", location={"sheet": "大纲", "cell": "B51"}),
    }
    bundle = DocumentBundle.from_documents([Document(doc_id="f1", file_name="a.xlsx", format="xlsx", registry=entries)])
    old = {"meta": {"source_file": "a.xlsx"}, "sections": [{"id": "S", "source_sheet": "大纲", "header_cell": "A1"}],
        "questions": [{"qid": "S8", "section_id": "S", "type": "single_choice", "text": "城市", "evidence": {"sheet": "S表", "cell": "B50"}, "placeholder": {"text": "插入城市列表", "cell": "B51"}}]}
    result = adapt_legacy_questionnaire(old, bundle)
    assert result.questions[0].placeholder.source_refs == ["correct"]
    assert not any(i.code == "SOURCE_MISSING" for i in result.parse_quality.issues)


def test_real_xlsx_reader_and_legacy_adapter():
    from app.utils.survey_parser import parse_survey
    bundle = read_documents([FIXTURE])
    result = adapt_legacy_questionnaire(parse_survey(str(FIXTURE)), bundle)
    assert len(result.questions) == 41
    assert validate_questionnaire_v2(result) == []
    assert not any(i.code in {"SOURCE_MISSING", "SOURCE_AMBIGUOUS"} for i in result.parse_quality.issues)
    placeholder = next(q for q in result.questions if q.qid == "S8").placeholder
    assert bundle.registry[placeholder.source_refs[0]].location == {"sheet": "S-用户画像", "cell": "B51"}
    assert any("merged_range" in e.meta for e in bundle.registry.values())
    assert not bundle.check_references()
    report = report_for(result, bundle, build_document_index(bundle))
    assert report.status != "pass"  # 原问卷已有价格、时间及配额冲突，不能自动放行。


@pytest.mark.parametrize("suffix", ["txt", "md", "markdown", "csv", "html", "htm"])
def test_text_readers_preserve_codes_and_sources(tmp_path, suffix):
    body = {"csv": '题号,题干,编码\nS1,选择品牌,001\nS2,"第一行\n第二行",X1\n',
            "html": '<h1>测试问卷</h1><table><tr><th>题号</th><th>编码</th></tr><tr><td>S1</td><td>001</td></tr></table>'}.get(suffix)
    if suffix == "htm":
        body = '<p>S1 测试问卷 001</p>'
    path = tmp_path / f"survey.{suffix}"
    path.write_text(body or "测试问卷\nS1 选择品牌 001\nS2 价格接受度", encoding="utf-8")
    bundle = read_documents([path])
    assert any("001" in e.raw_text for e in bundle.registry.values())
    assert not bundle.check_references()
    assert DocumentBundle.model_validate(bundle.model_dump(mode="json")) == bundle
    if suffix == "csv":
        assert any(e.raw_text == "X1" for e in bundle.registry.values())
        assert any(e.raw_text == "第一行\n第二行" for e in bundle.registry.values())


def test_html_never_executes_or_fetches_images(tmp_path, monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("不允许联网")
    monkeypatch.setattr(socket, "create_connection", blocked)
    path = tmp_path / "a.html"
    path.write_text('<script>危险脚本</script><p>问卷</p><img src="https://invalid.example/a.png"><style>样式</style>', encoding="utf-8")
    doc = read_document(path)
    text = "".join(e.raw_text for e in doc.registry.values())
    assert "危险脚本" not in text and "样式" not in text
    assert any(w["code"] == "UNRECOGNIZED_IMAGE" for w in doc.warnings)


def make_docx(path, *, image=False, unsafe=False):
    image_xml = '<w:r><w:drawing><a:blip r:embed="rId1"/></w:drawing></w:r>' if image else ""
    prefix = '<!DOCTYPE x [<!ENTITY bad "内容">]>' if unsafe else ""
    xml = prefix + '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><w:body>' + (
        '<w:p><w:r><w:t>测试问卷</w:t></w:r>' + image_xml + '</w:p>'
        '<w:p><w:r><w:t>S1 请选择品牌</w:t></w:r></w:p>'
        '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>001</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>品牌A</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
        '<w:p><w:r><w:t>S2 您能接受的价格</w:t></w:r></w:p>'
    ) + '</w:body></w:document>'
    with ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", xml.encode("utf-8"))


def test_docx_order_cell_sources_and_image_warning(tmp_path):
    path = tmp_path / "问卷.docx"
    make_docx(path, image=True)
    doc = read_document(path)
    blocks = [b for b in doc.blocks if b.kind != "image"]
    assert [b.kind for b in blocks] == ["paragraph", "paragraph", "table", "paragraph"]
    assert blocks[2].rows == [["001", "品牌A"]]
    location = doc.registry[blocks[2].cell_sources[0][1]].location
    assert (location["table_index"], location["row"], location["col"]) == (0, 0, 1)
    assert any(w["code"] == "UNRECOGNIZED_IMAGE" for w in doc.warnings)
    assert classify_document(doc)["doc_type"] == "blank_questionnaire"


def test_docx_rejects_dtd(tmp_path):
    path = tmp_path / "a.docx"
    make_docx(path, unsafe=True)
    with pytest.raises(DocumentReadError) as exc:
        read_document(path)
    assert exc.value.code == "UNSAFE_XML"


def test_pdf_text_page_coordinates_and_empty_page(tmp_path):
    import fitz
    path = tmp_path / "a.pdf"
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_text((72, 72), "S1 Select a brand")
        pdf.new_page()
        pdf.save(path)
    doc = read_document(path)
    first = next(e for e in doc.registry.values() if e.kind == "rect")
    assert first.location["page"] == 1 and first.location["unit"] == "pt"
    assert doc.page_count == 2
    assert any(w["code"] == "PAGE_WITHOUT_TEXT" for w in doc.warnings)


@pytest.mark.parametrize("case", ["unknown", "empty", "size", "corrupt", "count"])
def test_read_limits_and_failures(tmp_path, case):
    path = tmp_path / ("a.doc" if case == "unknown" else "a.docx" if case == "corrupt" else "a.txt")
    path.write_text("" if case == "empty" else "不是压缩包", encoding="utf-8")
    if case == "empty":
        assert any(w["code"] == "EMPTY_DOCUMENT" for w in read_document(path).warnings)
    else:
        with pytest.raises(DocumentReadError):
            if case == "count":
                read_documents([])
            else:
                read_document(path, limits=ReaderLimits(max_file_bytes=1) if case == "size" else None)


def test_same_name_files_have_disjoint_stable_sources(tmp_path):
    paths = []
    for folder in ["one", "two"]:
        directory = tmp_path / folder
        directory.mkdir()
        path = directory / "a.txt"
        path.write_text("同名问卷", encoding="utf-8")
        paths.append(path)
    first = read_documents(paths)
    second = read_documents(paths)
    assert first == second
    assert len(first.registry) == 2
    assert {e.file_index for e in first.registry.values()} == {1, 2}


@pytest.mark.parametrize("text, expected", [
    ("测试问卷\nS1 请选择品牌\nS2 您的年龄", "blank_questionnaire"),
    ("测试问卷\nS1 请选择品牌\n答案：A\nS2 您的年龄", "filled_questionnaire"),
    ("配额\n男 >=30%\n女 >=30%", "quota_attachment"),
    ("这是一段无法判断用途的文字", "unknown"),
])
def test_classifier_conservative(tmp_path, text, expected):
    path = tmp_path / "a.txt"
    path.write_text(text, encoding="utf-8")
    doc = read_document(path)
    before = doc.model_dump()
    assert classify_document(doc)["doc_type"] == expected
    assert before == doc.model_dump()


def test_classifier_response_data(tmp_path):
    path = tmp_path / "answers.csv"
    path.write_text("respondent_id,S1,S2\n001,1,2\n002,2,3", encoding="utf-8")
    assert classify_document(read_document(path))["doc_type"] == "response_data"


def test_validator_pass_and_no_side_effects():
    q, bundle, index = valid_case()
    before = (q.model_dump(), copy.deepcopy(index), bundle.model_dump())
    report = report_for(q, bundle, index)
    assert report.status == "pass", report.model_dump()
    assert q.is_executable(bundle=bundle, document_index=index)
    assert before == (q.model_dump(), index, bundle.model_dump())
    assert not q.is_executable()  # 仅数据结构不能证明已校验。


@pytest.mark.parametrize("damage, expected", [
    ("empty", "EMPTY_QUESTIONNAIRE"), ("options", "SCHEMA_INVALID"),
    ("matrix", "SCHEMA_INVALID"), ("duplicate", "DUPLICATE_ID"),
    ("ghost", "SOURCE_MISSING"), ("condition", "CONDITION_TARGET_MISSING"),
    ("routing", "ROUTING_OPTION_MISSING"), ("error_count", "BROKEN"),
    ("unresolved", "UNRESOLVED_QUESTION"), ("bad_condition_type", "CONDITION_INVALID"),
])
def test_validator_rejects_counterexamples(damage, expected):
    q, bundle, index = valid_case()
    data = q.model_dump(by_alias=True, mode="json")
    question = data["questions"][0]
    if damage == "empty":
        data["questions"] = []
    elif damage == "options":
        question["options"] = []
    elif damage == "matrix":
        question["type"] = "matrix_scale"
    elif damage == "duplicate":
        data["questions"].append(copy.deepcopy(question))
    elif damage == "ghost":
        question["source_refs"] = ["missing"]
    elif damage == "condition":
        question["respondent_condition"]["parsed"] = {"operator": "and", "conditions": [{"operator": "equals", "qid": "Z99", "value": "1"}]}
    elif damage == "routing":
        question["routing_rules"] = [{"when": {"operator": "selected", "option_codes": ["999"]}, "action": "terminate"}]
    elif damage == "error_count":
        data["parse_quality"]["issues"] = [{"code": "BROKEN", "severity": "error", "message": "实际错误"}]
    elif damage == "bad_condition_type":
        question["respondent_condition"]["parsed"] = {"operator": []}
    else:
        question["unresolved"] = {"reason": "规则不确定", "raw": "原文", "source_refs": ["q"]}
    report = report_for(data, bundle, index)
    assert report.status == "block", report.model_dump()
    assert expected in codes(report)


@pytest.mark.parametrize("data", [None, [], {"questions": None}, {"meta": {"schema_version": "1.0"}}])
def test_validator_malformed_payload_returns_report(data):
    assert report_for(data).status == "block"


def test_cross_section_reference_waits_until_global_validation():
    q, bundle, index = valid_case()
    questions = q.model_dump(by_alias=True, mode="json")["questions"]
    questions[0]["respondent_condition"]["parsed"] = {"operator": "equals", "qid": "NEXT", "value": "1"}
    local = QuestionnaireValidator().validate_section(questions, bundle.registry)
    assert local.status == "pass"
    assert local.scope == "section"
    data = q.model_dump(by_alias=True, mode="json")
    data["questions"] = questions
    assert "CONDITION_TARGET_MISSING" in codes(report_for(data, bundle, index))


def test_unrecognized_image_and_uncovered_text_require_confirmation():
    q, bundle, _ = valid_case()
    doc = bundle.documents[0].model_copy(deep=True)
    doc.registry["img"] = source("img", kind="image", location={"status": "unrecognized"})
    doc.registry["extra"] = source("extra", "尚未解析的价格条件")
    doc.blocks.append(DocumentBlock(block_id="extra", kind="paragraph", text="未解析", source_refs=["extra"]))
    bundle = DocumentBundle.from_documents([doc])
    report = report_for(q, bundle, build_document_index(bundle))
    assert report.status == "confirm"
    assert {"UNRECOGNIZED_IMAGE", "UNCOVERED_CONTENT"} <= codes(report)
    assert not q.is_executable(bundle=bundle, document_index=build_document_index(bundle))


def test_missing_question_index_is_blocking():
    q, bundle, index = valid_case()
    index["question_index"] = [{"qid": "S2", "source_refs": ["q"]}]
    assert "QUESTION_MISSING" in codes(report_for(q, bundle, index))


def test_source_conflict_needs_confirmation():
    q, bundle, index = valid_case()
    data = q.model_dump(by_alias=True, mode="json")
    data["questions"][0]["outline"] = {"text": "不同价格", "conflict": True, "source_refs": ["q"]}
    assert report_for(data, bundle, index).status == "confirm"


def test_dependency_cycle_is_blocking():
    q, bundle, index = valid_case()
    data = q.model_dump(by_alias=True, mode="json")
    data["questions"][0]["respondent_condition"]["parsed"] = {"operator": "equals", "qid": "S1", "value": "1"}
    assert "DEPENDENCY_CYCLE" in codes(report_for(data, bundle, index))


def test_partial_condition_cannot_pass():
    q, bundle, index = valid_case()
    data = q.model_dump(by_alias=True, mode="json")
    data["questions"][0]["respondent_condition"] = {"raw": "S2=1且S3=2", "parsed": {"operator": "equals", "qid": "S2", "value": "1"}}
    assert "PARTIAL_CONDITION" in codes(report_for(data, bundle, index))


def test_markdown_images_are_not_silently_ignored(tmp_path):
    path = tmp_path / "a.md"
    path.write_text("问卷\n![产品介绍](https://invalid.example/product.png)\nS1 是否愿意购买", encoding="utf-8")
    assert any(w["code"] == "UNRECOGNIZED_IMAGE" for w in read_document(path).warnings)


def test_quota_alias_and_mismatch_report():
    q, bundle, index = valid_case()
    data = q.model_dump(by_alias=True, mode="json")
    data["questions"][0]["quota_key"] = "SHARED"
    data["quota"] = {"dimensions": [{"key": "SHARED", "buckets": [
        {"name": "品牌A", "quota": 0.4, "condition": {"raw": "SHARED=1", "parsed": {"operator": "equals", "qid": "SHARED", "value": "1"}}},
        {"name": "品牌B", "quota": 0.5, "condition": {"raw": "SHARED=2", "parsed": {"operator": "equals", "qid": "SHARED", "value": "2"}}},
    ]}]}
    report = report_for(data, bundle, index)
    assert report.status == "confirm", report.model_dump()
    assert "QUOTA_SUM_MISMATCH" in codes(report)


def test_pdf_scanned_image_is_flagged(tmp_path):
    import fitz
    path = tmp_path / "scan.pdf"
    with fitz.open() as pdf:
        page = pdf.new_page()
        # 用极小的内存位图模拟扫描页，不使用外部图片或网络。
        pix = fitz.Pixmap(fitz.csRGB, (0, 0, 2, 2), 0)
        pix.clear_with(255)
        page.insert_image(fitz.Rect(0, 0, 100, 100), pixmap=pix)
        pdf.save(path)
    doc = read_document(path)
    assert {"UNRECOGNIZED_IMAGE", "PAGE_WITHOUT_TEXT", "EMPTY_DOCUMENT"} <= {w["code"] for w in doc.warnings}


def test_reader_cell_limit(tmp_path):
    path = tmp_path / "large.csv"
    path.write_text("a,b\nc,d", encoding="utf-8")
    with pytest.raises(DocumentReadError) as exc:
        read_document(path, limits=ReaderLimits(max_cells=2))
    assert exc.value.code == "CELL_LIMIT"


def test_numeric_data_without_survey_markers_remains_unknown(tmp_path):
    path = tmp_path / "unknown.csv"
    path.write_text("id,value\n1,2\n2,3\n3,4", encoding="utf-8")
    assert classify_document(read_document(path))["doc_type"] == "unknown"
