import json
import os
import zipfile
from io import BytesIO

import fitz

from app.config import Config
from app.services.report_analytics import ReportAnalyticsService
from app.services.report_pdf import ReportPdfService


def _write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _prepare_report(tmp_path, monkeypatch):
    uploads = tmp_path / "uploads"
    reports = uploads / "reports"
    simulations = uploads / "simulations"
    report_id = "report_test"
    simulation_id = "sim_test"
    report_dir = reports / report_id
    simulation_dir = simulations / simulation_id

    monkeypatch.setattr(Config, "UPLOAD_FOLDER", str(uploads))
    monkeypatch.setattr(ReportAnalyticsService, "REPORTS_DIR", str(reports))
    monkeypatch.setattr(ReportAnalyticsService, "SIMULATIONS_DIR", str(simulations))
    monkeypatch.setenv(
        "REPORT_PDF_FONT_PATH",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    )

    _write_json(report_dir / "meta.json", {
        "report_id": report_id,
        "simulation_id": simulation_id,
        "graph_id": "graph_test",
        "status": "completed",
        "completed_at": "2026-08-21T12:00:00",
        "outline": {
            "title": "消费者市场测试报告",
            "summary": "用于验证完整统计和导出。",
            "sections": [{"title": "结论"}],
        },
        "markdown_content": "# 结论\n\n市场反馈积极。\n\n> 数据来源于模拟日志。",
    })
    _write_json(simulation_dir / "run_state.json", {
        "runner_status": "completed",
        "current_round": 2,
        "total_rounds": 2,
    })
    _write_json(simulation_dir / "simulation_config.json", {
        "time_config": {"minutes_per_round": 60},
        "agent_configs": [{"agent_id": 1}, {"agent_id": 2}],
    })
    _write_json(simulation_dir / "consumer_profiles.json", [{
        "consumer_profile": {
            "dynamic_state": {"awareness": 80, "interest": 70},
            "consumption_decision": {"quality_orientation": 75},
        }
    }])
    actions = [
        {"round_num": 1, "agent_id": 1, "agent_name": "消费者甲", "action_type": "CREATE_POST"},
        {"round_num": 2, "agent_id": 2, "agent_name": "消费者乙", "action_type": "LIKE_POST"},
    ]
    for platform, rows in (("twitter", actions), ("reddit", actions[:1])):
        path = simulation_dir / platform / "actions.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows), encoding="utf-8")
    return report_id, report_dir


def test_analytics_and_machine_readable_exports(tmp_path, monkeypatch):
    report_id, report_dir = _prepare_report(tmp_path, monkeypatch)

    analytics = ReportAnalyticsService.generate(report_id)

    assert analytics["overview"]["total_actions"] == 3
    assert analytics["overview"]["active_agents"] == 2
    assert [item["round_num"] for item in analytics["timeline"]] == [1, 2]
    assert (report_dir / "analytics.json").exists()
    assert "消费者市场测试报告" in ReportAnalyticsService.build_json_export(report_id).decode("utf-8")

    with zipfile.ZipFile(BytesIO(ReportAnalyticsService.build_csv_zip(report_id))) as archive:
        assert set(archive.namelist()) == {
            "overview.csv",
            "timeline.csv",
            "action_distribution.csv",
            "top_agents.csv",
            "all_agents.csv",
            "consumer_dynamic_state.csv",
            "consumer_decision.csv",
            "graph_statistics.csv",
            "evidence_statistics.csv",
        }
        assert archive.read("timeline.csv").startswith(b"\xef\xbb\xbf")


def test_pdf_contains_charts_body_and_appendix(tmp_path, monkeypatch):
    report_id, _report_dir = _prepare_report(tmp_path, monkeypatch)
    if not os.path.isfile(os.environ["REPORT_PDF_FONT_PATH"]):
        monkeypatch.setenv("REPORT_PDF_FONT_PATH", "/System/Library/Fonts/STHeiti Medium.ttc")

    pdf_path = ReportPdfService.build(report_id)
    document = fitz.open(pdf_path)
    text = "\n".join(page.get_text() for page in document)

    assert document.page_count >= 5
    assert "消费者市场测试报告" in text
    assert "图1 每轮动作趋势" in text
    assert "图6 消费者购买决策偏好" in text
    assert "重点分析结论" in text
    assert "完整分析报告原文" in text
    assert "数据附录" in text
