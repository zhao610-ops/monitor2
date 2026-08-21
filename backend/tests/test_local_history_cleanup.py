import json
import os
from datetime import datetime, timedelta

from app import create_app
from app.config import Config
from app.models.project import ProjectManager, ProjectStatus
from app.services.simulation_manager import SimulationManager


def test_missing_simulation_read_does_not_create_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(SimulationManager, "SIMULATION_DATA_DIR", str(tmp_path))
    manager = SimulationManager()

    assert manager.get_simulation("sim-missing") is None
    assert not (tmp_path / "sim-missing").exists()


def test_cleanup_empty_simulation_dirs_respects_retention(tmp_path, monkeypatch):
    monkeypatch.setattr(SimulationManager, "SIMULATION_DATA_DIR", str(tmp_path))
    old_empty = tmp_path / "sim-old-empty"
    old_empty.mkdir()
    old_timestamp = (datetime.now() - timedelta(hours=48)).timestamp()
    os.utime(old_empty, (old_timestamp, old_timestamp))

    recent_empty = tmp_path / "sim-recent-empty"
    recent_empty.mkdir()
    populated = tmp_path / "sim-populated"
    populated.mkdir()
    (populated / "state.json").write_text("{}", encoding="utf-8")

    deleted = SimulationManager().cleanup_empty_simulation_dirs(24)

    assert deleted == ["sim-old-empty"]
    assert not old_empty.exists()
    assert recent_empty.exists()
    assert populated.exists()


def test_cleanup_orphaned_drafts_only_removes_safe_projects(tmp_path, monkeypatch):
    monkeypatch.setattr(ProjectManager, "PROJECTS_DIR", str(tmp_path))
    old_time = (datetime.now() - timedelta(hours=48)).isoformat()

    def write_project(project_id, status, graph_id=None, updated_at=old_time):
        project_dir = tmp_path / project_id
        project_dir.mkdir()
        data = {
            "project_id": project_id,
            "name": project_id,
            "status": status,
            "created_at": old_time,
            "updated_at": updated_at,
            "graph_id": graph_id,
        }
        (project_dir / "project.json").write_text(
            json.dumps(data, ensure_ascii=False),
            encoding="utf-8",
        )

    write_project("proj-orphan", ProjectStatus.CREATED.value)
    write_project("proj-referenced", ProjectStatus.CREATED.value)
    write_project("proj-with-graph", ProjectStatus.FAILED.value, "graph-1")
    write_project(
        "proj-recent",
        ProjectStatus.CREATED.value,
        updated_at=datetime.now().isoformat(),
    )
    write_project("proj-completed", ProjectStatus.GRAPH_COMPLETED.value)

    deleted = ProjectManager.cleanup_orphaned_drafts(
        {"proj-referenced"},
        retention_hours=24,
    )

    assert deleted == ["proj-orphan"]
    assert not (tmp_path / "proj-orphan").exists()
    assert (tmp_path / "proj-referenced").exists()
    assert (tmp_path / "proj-with-graph").exists()
    assert (tmp_path / "proj-recent").exists()
    assert (tmp_path / "proj-completed").exists()


def test_first_real_request_cleans_stale_local_data(tmp_path, monkeypatch):
    projects_dir = tmp_path / "projects"
    simulations_dir = tmp_path / "simulations"
    projects_dir.mkdir()
    simulations_dir.mkdir()
    monkeypatch.setattr(ProjectManager, "PROJECTS_DIR", str(projects_dir))
    monkeypatch.setattr(
        SimulationManager,
        "SIMULATION_DATA_DIR",
        str(simulations_dir),
    )

    old_time = (datetime.now() - timedelta(hours=48)).isoformat()
    project_dir = projects_dir / "proj-orphan"
    project_dir.mkdir()
    (project_dir / "project.json").write_text(
        json.dumps(
            {
                "project_id": "proj-orphan",
                "name": "孤立项目",
                "status": ProjectStatus.CREATED.value,
                "created_at": old_time,
                "updated_at": old_time,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    empty_simulation_dir = simulations_dir / "sim-empty"
    empty_simulation_dir.mkdir()
    old_timestamp = (datetime.now() - timedelta(hours=48)).timestamp()
    os.utime(empty_simulation_dir, (old_timestamp, old_timestamp))

    class RuntimeConfig(Config):
        TESTING = False
        LOCAL_HISTORY_RETENTION_HOURS = 24

    app = create_app(RuntimeConfig)
    response = app.test_client().get("/health")

    assert response.status_code == 200
    assert not project_dir.exists()
    assert not empty_simulation_dir.exists()
