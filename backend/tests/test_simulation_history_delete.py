from contextlib import nullcontext
from types import SimpleNamespace

from flask import Flask, jsonify

from app.api import graph as graph_api
from app.api import simulation as simulation_api
from app.services.simulation_manager import SimulationManager
from app.services.simulation_runner import RunnerStatus


def _json_result(result):
    if isinstance(result, tuple):
        response, status = result
    else:
        response, status = result, result.status_code
    return response.get_json(), status


def _simulation(simulation_id="sim-target", project_id="proj-1"):
    return SimpleNamespace(
        simulation_id=simulation_id,
        project_id=project_id,
        graph_id="graph-1",
    )


def _prepare_safe_runtime(monkeypatch):
    monkeypatch.setattr(
        simulation_api.SimulationRunner,
        "get_run_state",
        classmethod(lambda _cls, _simulation_id: None),
    )
    monkeypatch.setattr(simulation_api.SimulationRunner, "_processes", {})
    monkeypatch.setattr(simulation_api.SimulationRunner, "_run_states", {})
    monkeypatch.setattr(simulation_api.SimulationRunner, "_graph_memory_enabled", {})
    monkeypatch.setattr(simulation_api.SimulationRunner, "_manual_stop_requests", set())
    monkeypatch.setattr(
        simulation_api.ZepGraphMemoryManager,
        "get_simulation_ids",
        classmethod(lambda _cls: []),
    )
    monkeypatch.setattr(simulation_api, "get_graph_readers", lambda _graph_id: [])


def test_running_history_cannot_be_deleted(monkeypatch):
    target = _simulation()
    manager = SimpleNamespace(get_simulation=lambda _simulation_id: target)
    monkeypatch.setattr(simulation_api, "SimulationManager", lambda: manager)
    monkeypatch.setattr(
        simulation_api.SimulationRunner,
        "get_run_state",
        classmethod(
            lambda _cls, _simulation_id: SimpleNamespace(
                runner_status=RunnerStatus.RUNNING
            )
        ),
    )
    monkeypatch.setattr(simulation_api.SimulationRunner, "_processes", {})

    app = Flask(__name__)
    with app.test_request_context(
        "/api/simulation/history/sim-target",
        method="DELETE",
        headers={"Accept-Language": "zh"},
    ):
        body, status = _json_result(
            simulation_api.delete_simulation_history("sim-target")
        )

    assert status == 409
    assert body["success"] is False
    assert "正在运行" in body["error"]


def test_deleting_one_history_keeps_shared_project(monkeypatch):
    _prepare_safe_runtime(monkeypatch)
    target = _simulation()
    sibling = _simulation("sim-sibling")
    deleted = []
    manager = SimpleNamespace(
        get_simulation=lambda _simulation_id: target,
        list_simulations=lambda project_id=None: [target, sibling],
        delete_simulation=lambda simulation_id: deleted.append(
            ("simulation", simulation_id)
        ) or True,
    )
    monkeypatch.setattr(simulation_api, "SimulationManager", lambda: manager)
    monkeypatch.setattr(
        simulation_api.ProjectManager,
        "get_project",
        classmethod(lambda _cls, _project_id: SimpleNamespace()),
    )
    report = SimpleNamespace(report_id="report-1")
    monkeypatch.setattr(
        simulation_api.ReportManager,
        "list_reports",
        classmethod(lambda _cls, **_kwargs: [report]),
    )
    monkeypatch.setattr(
        simulation_api.ReportManager,
        "delete_report",
        classmethod(
            lambda _cls, report_id: deleted.append(("report", report_id)) or True
        ),
    )

    app = Flask(__name__)
    with app.test_request_context(
        "/api/simulation/history/sim-target",
        method="DELETE",
    ):
        body, status = _json_result(
            simulation_api.delete_simulation_history("sim-target")
        )

    assert status == 200
    assert body["data"]["project_deleted"] is False
    assert deleted == [("report", "report-1"), ("simulation", "sim-target")]


def test_last_history_deletes_project_before_local_history(monkeypatch):
    _prepare_safe_runtime(monkeypatch)
    target = _simulation()
    events = []
    manager = SimpleNamespace(
        get_simulation=lambda _simulation_id: target,
        list_simulations=lambda project_id=None: [target],
        delete_simulation=lambda simulation_id: events.append(
            ("simulation", simulation_id)
        ) or True,
    )
    monkeypatch.setattr(simulation_api, "SimulationManager", lambda: manager)
    monkeypatch.setattr(
        simulation_api.ProjectManager,
        "get_project",
        classmethod(lambda _cls, _project_id: SimpleNamespace()),
    )
    monkeypatch.setattr(
        simulation_api.ReportManager,
        "list_reports",
        classmethod(lambda _cls, **_kwargs: []),
    )
    monkeypatch.setattr(
        graph_api,
        "_project_build_lock",
        lambda _project_id: nullcontext(),
    )

    def delete_project(project_id):
        events.append(("project", project_id))
        return jsonify({"success": True})

    monkeypatch.setattr(graph_api, "_delete_project_impl", delete_project)

    app = Flask(__name__)
    with app.test_request_context(
        "/api/simulation/history/sim-target",
        method="DELETE",
    ):
        body, status = _json_result(
            simulation_api.delete_simulation_history("sim-target")
        )

    assert status == 200
    assert body["data"]["project_deleted"] is True
    assert events == [("project", "proj-1"), ("simulation", "sim-target")]


def test_project_delete_conflict_preserves_local_history(monkeypatch):
    _prepare_safe_runtime(monkeypatch)
    target = _simulation()
    deleted = []
    manager = SimpleNamespace(
        get_simulation=lambda _simulation_id: target,
        list_simulations=lambda project_id=None: [target],
        delete_simulation=lambda simulation_id: deleted.append(simulation_id) or True,
    )
    monkeypatch.setattr(simulation_api, "SimulationManager", lambda: manager)
    monkeypatch.setattr(
        simulation_api.ProjectManager,
        "get_project",
        classmethod(lambda _cls, _project_id: SimpleNamespace()),
    )
    monkeypatch.setattr(
        simulation_api.ReportManager,
        "list_reports",
        classmethod(lambda _cls, **_kwargs: []),
    )
    monkeypatch.setattr(
        graph_api,
        "_project_build_lock",
        lambda _project_id: nullcontext(),
    )
    monkeypatch.setattr(
        graph_api,
        "_delete_project_impl",
        lambda _project_id: (
            jsonify({"success": False, "error": "graph in use"}),
            409,
        ),
    )

    app = Flask(__name__)
    with app.test_request_context(
        "/api/simulation/history/sim-target",
        method="DELETE",
    ):
        body, status = _json_result(
            simulation_api.delete_simulation_history("sim-target")
        )

    assert status == 409
    assert body["error"] == "graph in use"
    assert deleted == []


def test_simulation_manager_delete_is_scoped_to_one_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(SimulationManager, "SIMULATION_DATA_DIR", str(tmp_path))
    target = tmp_path / "sim-target"
    target.mkdir()
    (target / "state.json").write_text("{}", encoding="utf-8")
    sibling = tmp_path / "sim-sibling"
    sibling.mkdir()

    manager = SimulationManager()

    assert manager.delete_simulation("sim-target") is True
    assert target.exists() is False
    assert sibling.exists() is True
    assert manager.delete_simulation("..") is False
