from app.models.project import Project
from app.services.simulation_manager import SimulationState
from app.utils.locale import normalize_locale


def test_old_project_infers_chinese_content_locale():
    project = Project.from_dict({
        "project_id": "proj_legacy_zh",
        "status": "created",
        "simulation_requirement": "预测新品的购买意愿",
    })

    assert project.content_locale == "zh"


def test_old_project_infers_english_content_locale():
    project = Project.from_dict({
        "project_id": "proj_legacy_en",
        "status": "created",
        "simulation_requirement": "Forecast purchase intent for a new product",
    })

    assert project.content_locale == "en"


def test_explicit_project_content_locale_is_preserved():
    project = Project.from_dict({
        "project_id": "proj_explicit",
        "status": "created",
        "content_locale": "en",
        "simulation_requirement": "预测新品的购买意愿",
    })

    assert project.content_locale == "en"
    assert project.to_dict()["content_locale"] == "en"


def test_simulation_state_serializes_content_locale():
    state = SimulationState(
        simulation_id="sim_locale",
        project_id="proj_locale",
        graph_id="graph_locale",
        content_locale="en",
    )

    assert state.to_dict()["content_locale"] == "en"
    assert state.to_simple_dict()["content_locale"] == "en"


def test_unsupported_locale_falls_back_to_chinese():
    assert normalize_locale("fr") == "zh"
