"""Tests for the SQLite project/job stores (Task 3.2).

The stores are the backend's own state, so the tests check the things that can
silently go wrong instead of just "a row came back":

* the project and job lifecycles (``new`` → ``network_ready``;
  ``queued`` → ``running`` → ``done``) survive a roundtrip, and every write
  refreshes the timestamps;
* unknown ids return ``None`` rather than raising or inventing a row;
* ids really are ``p_<8hex>`` / ``j_<8hex>`` and unique;
* the on-disk schema and WAL mode are what Phase 3 later assumes
  (``docs/api.md`` and ``docs/tasks/phase-3.md`` Task 3.2);
* invalid field names/values are rejected loudly, because a typo'd status is
  a row no query will ever find again.

Every test uses a database under pytest's ``tmp_path``; the real
``data/app.db`` is only referenced as a path constant.
"""

import json
import re
import sqlite3
from pathlib import Path

import pytest

from app import config, db


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    """A throwaway database file; never ``data/app.db``."""
    return tmp_path / "app.db"


def test_project_roundtrip(db_path: Path) -> None:
    created = db.create_project(
        db_path, name="National Ave x Tupi St", source="osm_file"
    )

    assert re.fullmatch(r"p_[0-9a-f]{8}", created["id"])
    assert created["name"] == "National Ave x Tupi St"
    assert created["source"] == "osm_file"
    assert created["junction_id"] is None
    assert created["status"] == "new"
    assert created["created_at"].endswith("+00:00")  # aware UTC timestamp

    fetched = db.get_project(created["id"], db_path)
    assert type(fetched) is dict  # a plain dict, not a sqlite3.Row
    assert fetched == created
    assert db.list_projects(db_path) == [created]

    # Junction selection: Task 3.3 picks the target junction after the build.
    selected = db.update_project(
        created["id"], db_path, junction_id="4", status="network_ready"
    )
    assert selected["junction_id"] == "4"
    assert selected["status"] == "network_ready"
    assert selected["created_at"] == created["created_at"]  # never rewritten
    assert db.get_project(created["id"], db_path) == selected

    # Demand upload later moves it to demand_ready; the name stays editable.
    ready = db.update_project(created["id"], db_path, status="demand_ready")
    assert ready["status"] == "demand_ready"
    assert ready["junction_id"] == "4"
    assert db.list_projects(db_path) == [ready]


def test_job_roundtrip(db_path: Path) -> None:
    project = db.create_project(db_path, name="Fixture", source="bbox")

    queued = db.insert_job(db_path, kind="optimize", project_id=project["id"])
    assert re.fullmatch(r"j_[0-9a-f]{8}", queued["id"])
    assert queued["kind"] == "optimize"
    assert queued["project_id"] == project["id"]
    assert queued["status"] == "queued"
    assert queued["progress"] == 0
    assert queued["step"] is None
    assert queued["error_json"] is None
    assert queued["result_path"] is None
    assert queued["created_at"].endswith("+00:00")
    assert queued["updated_at"] == queued["created_at"]
    assert db.get_job(queued["id"], db_path) == queued

    # The runner flips it to running and reports progress while it works.
    running = db.update_job(
        queued["id"],
        db_path,
        status="running",
        progress=37,
        step="evaluating candidate 15/41",
    )
    assert running["status"] == "running"
    assert running["progress"] == 37
    assert running["step"] == "evaluating candidate 15/41"
    assert running["created_at"] == queued["created_at"]

    # Finally done, with the result file on disk.
    result_path = f"results/{queued['id']}.json"
    done = db.update_job(
        queued["id"],
        db_path,
        status="done",
        progress=100,
        step="complete",
        result_path=result_path,
    )
    assert done["status"] == "done"
    assert done["progress"] == 100
    assert done["step"] == "complete"
    assert done["result_path"] == result_path
    assert done["error_json"] is None
    assert done["created_at"] == queued["created_at"]
    assert db.get_job(queued["id"], db_path) == done


def test_failed_job_stores_the_error_envelope(db_path: Path) -> None:
    project = db.create_project(db_path, name="Fixture", source="bbox")
    job = db.insert_job(db_path, kind="simulate", project_id=project["id"])
    envelope = {
        "error": {
            "code": "SUMO_FAILED",
            "message": "SUMO exited with code 1",
            "details": ["Error: no route for vehicle 'v1'"],
        }
    }

    failed = db.update_job(job["id"], db_path, status="failed", error_json=envelope)
    assert failed["status"] == "failed"
    # error_json is JSON text in the row; the API layer parses it back.
    assert json.loads(failed["error_json"]) == envelope
    assert db.get_job(job["id"], db_path)["error_json"] == failed["error_json"]

    # An already-serialized string is accepted too (no double encoding).
    text = json.dumps(envelope, sort_keys=True)
    again = db.update_job(job["id"], db_path, error_json=text)
    assert again["error_json"] == text


def test_unknown_ids_return_none(db_path: Path) -> None:
    assert db.get_project("p_ffffffff", db_path) is None
    assert db.update_project("p_ffffffff", db_path, status="new") is None
    assert db.get_job("j_ffffffff", db_path) is None
    assert db.update_job("j_ffffffff", db_path, status="done") is None

    # An unknown update writes nothing: the tables stay empty.
    assert db.list_projects(db_path) == []
    assert db.list_jobs(db_path=db_path) == []


def test_ids_are_unique_and_prefixed(db_path: Path) -> None:
    project_ids = [
        db.create_project(db_path, name=f"Project {index}", source="bbox")["id"]
        for index in range(5)
    ]
    job_ids = [
        db.insert_job(db_path, kind="simulate", project_id=project_ids[0])["id"]
        for _ in range(5)
    ]

    assert all(re.fullmatch(r"p_[0-9a-f]{8}", project_id) for project_id in project_ids)
    assert all(re.fullmatch(r"j_[0-9a-f]{8}", job_id) for job_id in job_ids)
    assert len(set(project_ids)) == 5
    assert len(set(job_ids)) == 5


def test_lists_and_job_filter(db_path: Path) -> None:
    assert db.list_projects(db_path) == []
    assert db.list_jobs(db_path=db_path) == []

    first = db.create_project(db_path, name="First", source="bbox")
    second = db.create_project(db_path, name="Second", source="osm_file")
    assert {row["id"] for row in db.list_projects(db_path)} == {first["id"], second["id"]}

    job_a = db.insert_job(db_path, kind="simulate", project_id=first["id"])
    job_b = db.insert_job(db_path, kind="optimize", project_id=first["id"])
    job_c = db.insert_job(db_path, kind="simulate", project_id=second["id"])

    assert {row["id"] for row in db.list_jobs(db_path=db_path)} == {
        job_a["id"],
        job_b["id"],
        job_c["id"],
    }
    assert {row["id"] for row in db.list_jobs(first["id"], db_path)} == {
        job_a["id"],
        job_b["id"],
    }
    assert [row["id"] for row in db.list_jobs(second["id"], db_path)] == [job_c["id"]]


def test_store_creates_missing_parent_directories(tmp_path: Path) -> None:
    nested = tmp_path / "does" / "not" / "exist" / "app.db"
    project = db.create_project(nested, name="Lazy dirs", source="bbox")

    assert nested.exists()
    assert db.get_project(project["id"], nested) == project


def test_schema_and_wal_are_what_phase_3_expects(db_path: Path) -> None:
    db.create_project(db_path, name="Fixture", source="bbox")

    # Read the file with a plain connection: the on-disk truth, not our helper.
    connection = sqlite3.connect(str(db_path))
    try:
        # WAL: the API can read jobs while a worker writes progress.
        assert connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"

        project_columns = connection.execute("PRAGMA table_info(projects)").fetchall()
        assert [row[1] for row in project_columns] == [
            "id",
            "name",
            "source",
            "junction_id",
            "status",
            "created_at",
        ]
        assert [row[1] for row in project_columns if row[5]] == ["id"]  # PK

        job_columns = connection.execute("PRAGMA table_info(jobs)").fetchall()
        assert [row[1] for row in job_columns] == [
            "id",
            "kind",
            "project_id",
            "status",
            "progress",
            "step",
            "error_json",
            "result_path",
            "created_at",
            "updated_at",
        ]
        assert [row[1] for row in job_columns if row[5]] == ["id"]
        # progress is an integer, not text: it is compared and ranged later.
        assert dict((row[1], row[2]) for row in job_columns)["progress"] == "INTEGER"
    finally:
        connection.close()


def test_invalid_fields_and_values_are_rejected(db_path: Path) -> None:
    project = db.create_project(db_path, name="Fixture", source="bbox")
    job = db.insert_job(db_path, kind="simulate", project_id=project["id"])

    with pytest.raises(ValueError):
        db.create_project(db_path, name="", source="bbox")
    with pytest.raises(ValueError):
        db.create_project(db_path, name="Fixture", source="google")

    # source is fixed at creation; updated_at belongs to the store.
    with pytest.raises(ValueError):
        db.update_project(project["id"], db_path, source="osm_file")
    with pytest.raises(ValueError):
        db.update_project(project["id"], db_path, status="made_up")
    with pytest.raises(ValueError):
        db.update_project(project["id"], db_path)

    with pytest.raises(ValueError):
        db.update_job(job["id"], db_path, updated_at="yesterday")
    with pytest.raises(ValueError):
        db.update_job(job["id"], db_path, status="made_up")
    with pytest.raises(ValueError):
        db.update_job(job["id"], db_path, progress=101)
    with pytest.raises(ValueError):
        db.update_job(job["id"], db_path, error_json=["not", "an", "envelope"])

    # Nothing above changed the rows.
    assert db.get_project(project["id"], db_path)["status"] == "new"
    unchanged = db.get_job(job["id"], db_path)
    assert unchanged["status"] == "queued"
    assert unchanged["updated_at"] == unchanged["created_at"]


def test_default_database_is_data_app_db() -> None:
    # The real store defaults to config.DATA_DIR / "app.db"; tests always pass
    # an explicit tmp path instead, so this assertion touches only the constant.
    assert db.DEFAULT_DB_PATH == Path(config.DATA_DIR) / "app.db"
