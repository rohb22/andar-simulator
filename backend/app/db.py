"""SQLite stores for projects and jobs (Phase 3 Task 3.2).

The backend keeps its own state in one SQLite file, ``data/app.db`` by default
(AGENTS.md §3 and §11: SQLite plus files on disk, no external database, no
ORM). This module is deliberately a thin adapter over stdlib ``sqlite3``:

    projects(id TEXT PRIMARY KEY, name, source, junction_id, status, created_at)
    jobs(id TEXT PRIMARY KEY, kind, project_id, status, progress, step,
         error_json, result_path, created_at, updated_at)

The API layer (Tasks 3.3-3.8) owns the Pydantic schemas from ``docs/api.md``;
these helpers only move plain dicts in and out. Every read returns a freshly
built ``dict`` — never a ``sqlite3.Row`` — so callers cannot mutate the store
through a result object and no sqlite types leak upward.

Design choices, mirroring ``app.optimize.cache.RunCache`` (Task 2.11):

* **WAL mode**, so the API can read jobs while a worker writes progress
  (a reader never blocks the writer).
* **Lazy creation**: nothing happens at import time, and the parent directory
  is created on first use. Tests pass ``tmp_path`` so they never touch the
  real ``data/`` folder.
* **One short-lived connection per call**, opened and closed by the
  ``connect`` context manager. The helpers are plain module functions, so
  sharing one cached connection would need a lock; opening a connection per
  write is cheap for SQLite and makes the module thread-safe by construction
  (the job runner uses worker threads, Task 3.7).

Ids are ``p_<8hex>`` / ``j_<8hex>`` from ``uuid.uuid4().hex[:8]``, per the
contract in ``docs/api.md``. Timestamps are UTC ISO-8601 strings, second
resolution, with an explicit ``+00:00`` offset so they are unambiguous.

``jobs.error_json`` is stored as JSON *text*; ``update_job`` accepts either a
dict (serialized here) or an already-serialized string, and reads return the
stored text. The API layer parses it into the contract's ``error`` object.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from app import config

# Default database file inside config.DATA_DIR. Overridable per call so tests
# and future per-environment setups never touch the real data folder.
DEFAULT_DB_PATH = Path(config.DATA_DIR) / "app.db"

# Value sets from docs/api.md. Guarding them here turns a typo into a loud
# ValueError instead of a row no query will ever find again.
PROJECT_SOURCES = ("bbox", "osm_file")
PROJECT_STATUSES = ("new", "network_ready", "demand_ready")
JOB_KINDS = ("simulate", "optimize")
JOB_STATUSES = ("queued", "running", "done", "failed")

# Fields a caller may change; everything else in the row is the store's to own.
_PROJECT_MUTABLE_FIELDS = ("name", "junction_id", "status")
_JOB_MUTABLE_FIELDS = ("status", "progress", "step", "error_json", "result_path")

_SCHEMA_PROJECTS = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT,
    source TEXT,
    junction_id TEXT,
    status TEXT,
    created_at TEXT
)
"""

_SCHEMA_JOBS = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT,
    project_id TEXT,
    status TEXT,
    progress INTEGER,
    step TEXT,
    error_json TEXT,
    result_path TEXT,
    created_at TEXT,
    updated_at TEXT
)
"""


def _utc_now() -> str:
    """UTC ISO-8601 timestamp, second resolution, e.g. ``2026-12-07T08:00:00+00:00``."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _new_id(prefix: str) -> str:
    """``p_``/``j_`` plus 8 hex characters (docs/api.md id formats)."""
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _resolve_path(db_path) -> Path:
    """Explicit path if given, else the shared ``data/app.db``."""
    return DEFAULT_DB_PATH if db_path is None else Path(db_path)


@contextlib.contextmanager
def connect(db_path=None) -> Iterator[sqlite3.Connection]:
    """Open the database for one unit of work and close it on exit.

    The parent directory is created lazily, WAL is enabled and the tables are
    created if missing, so first use needs no separate migration step. Rows
    come back as ``sqlite3.Row`` inside the block; helper functions convert
    them to plain dicts before returning. A failing block is rolled back.
    """
    path = _resolve_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    # check_same_thread=False: a connection is never shared by these helpers,
    # but allowing hand-off keeps the door open for the job runner's threads.
    connection = sqlite3.connect(str(path), check_same_thread=False, timeout=30.0)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute(_SCHEMA_PROJECTS)
        connection.execute(_SCHEMA_JOBS)
        connection.commit()
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


# -- validation ------------------------------------------------------------


def _check_choice(field: str, value, allowed: tuple[str, ...]) -> None:
    if value not in allowed:
        options = ", ".join(repr(option) for option in allowed)
        raise ValueError(f"{field} must be one of {options}; got {value!r}")


def _check_text(field: str, value) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string; got {value!r}")


def _check_optional_text(field: str, value) -> None:
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{field} must be a string or None; got {value!r}")


def _serialize_error(error_json):
    """``error_json`` column value: dict → JSON text, string/None unchanged."""
    if error_json is None or isinstance(error_json, str):
        return error_json
    if isinstance(error_json, dict):
        # ensure_ascii=False keeps the envelope readable in the file.
        return json.dumps(error_json, ensure_ascii=False, sort_keys=True)
    raise ValueError(
        "error_json must be a dict (the error envelope), a JSON string or None; "
        f"got {type(error_json).__name__}"
    )


# -- projects --------------------------------------------------------------


def create_project(db_path=None, *, name: str, source: str) -> dict:
    """Insert one project (status ``new``, no junction yet) and return it."""
    _check_text("name", name)
    _check_choice("source", source, PROJECT_SOURCES)

    project = {
        "id": _new_id("p"),
        "name": name,
        "source": source,
        "junction_id": None,
        "status": "new",
        "created_at": _utc_now(),
    }
    with connect(db_path) as connection:
        connection.execute(
            "INSERT INTO projects (id, name, source, junction_id, status, created_at) "
            "VALUES (:id, :name, :source, :junction_id, :status, :created_at)",
            project,
        )
    return project


def get_project(project_id: str, db_path=None) -> dict | None:
    """The project row as a dict, or ``None`` for an unknown id."""
    with connect(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
    return None if row is None else dict(row)


def list_projects(db_path=None) -> list[dict]:
    """Every project, oldest first (id breaks same-second ties for stability)."""
    with connect(db_path) as connection:
        rows = connection.execute(
            "SELECT * FROM projects ORDER BY created_at, id"
        ).fetchall()
    return [dict(row) for row in rows]


def update_project(project_id: str, db_path=None, **fields) -> dict | None:
    """Update mutable project fields and return the fresh row; ``None`` if unknown.

    Only ``name``, ``junction_id`` and ``status`` may change. An empty update
    or an unknown field is a caller bug, so it raises instead of silently
    doing nothing.
    """
    unknown = sorted(set(fields) - set(_PROJECT_MUTABLE_FIELDS))
    if unknown:
        allowed = ", ".join(_PROJECT_MUTABLE_FIELDS)
        raise ValueError(
            f"unknown project field(s) {unknown}; mutable fields are {allowed}"
        )
    if not fields:
        raise ValueError("update_project needs at least one field to change")

    if "name" in fields:
        _check_text("name", fields["name"])
    if "status" in fields:
        _check_choice("status", fields["status"], PROJECT_STATUSES)
    _check_optional_text("junction_id", fields.get("junction_id"))

    # Column names come from the closed allow-list above, never from the caller.
    assignments = ", ".join(f"{field} = ?" for field in fields)
    with connect(db_path) as connection:
        cursor = connection.execute(
            f"UPDATE projects SET {assignments} WHERE id = ?",
            (*fields.values(), project_id),
        )
        if cursor.rowcount == 0:
            return None
    return get_project(project_id, db_path)


def delete_project(project_id: str, db_path=None) -> bool:
    """Delete one project row; ``True`` when a row was actually removed.

    Only the row: the project's folder and its jobs rows are the caller's to
    remove, because the API layer owns the files and wants the guard order
    (folder, then rows) to stay visible in ``DELETE /projects/{id}``.
    """
    with connect(db_path) as connection:
        cursor = connection.execute(
            "DELETE FROM projects WHERE id = ?", (project_id,)
        )
        return cursor.rowcount > 0


# -- jobs ------------------------------------------------------------------


def insert_job(db_path=None, *, kind: str, project_id: str) -> dict:
    """Queue one job (status ``queued``, progress 0) and return it."""
    _check_choice("kind", kind, JOB_KINDS)
    _check_text("project_id", project_id)

    now = _utc_now()
    job = {
        "id": _new_id("j"),
        "kind": kind,
        "project_id": project_id,
        "status": "queued",
        "progress": 0,
        "step": None,
        "error_json": None,
        "result_path": None,
        "created_at": now,
        "updated_at": now,
    }
    with connect(db_path) as connection:
        connection.execute(
            "INSERT INTO jobs (id, kind, project_id, status, progress, step, "
            "error_json, result_path, created_at, updated_at) VALUES (:id, :kind, "
            ":project_id, :status, :progress, :step, :error_json, :result_path, "
            ":created_at, :updated_at)",
            job,
        )
    return job


def get_job(job_id: str, db_path=None) -> dict | None:
    """The job row as a dict (``error_json`` is stored text), or ``None``."""
    with connect(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM jobs WHERE id = ?", (job_id,)
        ).fetchone()
    return None if row is None else dict(row)


def list_jobs(project_id: str | None = None, db_path=None) -> list[dict]:
    """Jobs oldest first; all of them, or only one project's when given an id."""
    with connect(db_path) as connection:
        if project_id is None:
            rows = connection.execute(
                "SELECT * FROM jobs ORDER BY created_at, id"
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM jobs WHERE project_id = ? ORDER BY created_at, id",
                (project_id,),
            ).fetchall()
    return [dict(row) for row in rows]


def delete_jobs_for_project(project_id: str, db_path=None) -> int:
    """Delete every jobs row of one project; return how many were removed.

    Called by ``DELETE /projects/{id}`` after the folder is gone, so no job row
    outlives the project it describes (a stale row would also block a future
    project that happened to reuse the id).
    """
    with connect(db_path) as connection:
        cursor = connection.execute(
            "DELETE FROM jobs WHERE project_id = ?", (project_id,)
        )
        return cursor.rowcount


def update_job(job_id: str, db_path=None, **fields) -> dict | None:
    """Update mutable job fields and return the fresh row; ``None`` if unknown.

    ``updated_at`` is set to now on every successful update and cannot be
    passed in. Only ``status``, ``progress``, ``step``, ``error_json`` and
    ``result_path`` may change.
    """
    unknown = sorted(set(fields) - set(_JOB_MUTABLE_FIELDS))
    if unknown:
        allowed = ", ".join(_JOB_MUTABLE_FIELDS)
        raise ValueError(f"unknown job field(s) {unknown}; mutable fields are {allowed}")
    if not fields:
        raise ValueError("update_job needs at least one field to change")

    if "status" in fields:
        _check_choice("status", fields["status"], JOB_STATUSES)
    if "progress" in fields:
        progress = fields["progress"]
        # bool is an int subclass; progress=True is a caller bug, not 1%.
        if (
            isinstance(progress, bool)
            or not isinstance(progress, int)
            or not 0 <= progress <= 100
        ):
            raise ValueError(f"progress must be an integer 0..100; got {progress!r}")
    _check_optional_text("step", fields.get("step"))
    _check_optional_text("result_path", fields.get("result_path"))
    if "error_json" in fields:
        fields["error_json"] = _serialize_error(fields["error_json"])

    assignments = ", ".join(f"{field} = ?" for field in fields)
    with connect(db_path) as connection:
        cursor = connection.execute(
            f"UPDATE jobs SET {assignments}, updated_at = ? WHERE id = ?",
            (*fields.values(), _utc_now(), job_id),
        )
        if cursor.rowcount == 0:
            return None
    return get_job(job_id, db_path)
