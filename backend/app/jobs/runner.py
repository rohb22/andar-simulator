"""Background job runner: ``queued -> running -> done | failed`` (Task 3.7).

Long work (a simulation, an optimization) must not block the API event loop, and
AGENTS.md §3 rules out Celery/Redis. The job runner is therefore one module-level
``concurrent.futures.ThreadPoolExecutor`` sized by the same CPU rule `/health`
reports (AGENTS.md §11: detect CPUs, never exceed them), plus the thin layer that
keeps the `jobs` table honest while a worker runs:

* ``startup()`` — create the executor and fail any row a previous process left
  ``running`` (docs/api.md, "Job lifecycle": backend restart marks them failed
  with "interrupted by restart").
* ``submit_job(kind, project_id, fn)`` — refuse if the project already has a
  queued/running job (one active job per project -> ``409 JOB_RUNNING``),
  insert the ``queued`` row, then hand ``fn`` to a worker thread.
* the worker wrapper — flip to ``running``, give ``fn`` a ``progress(pct, step)``
  callback that writes ``job.progress``/``job.step``, persist the result JSON
  under ``<data_root>/projects/<id>/results/<job_id>.json``, then flip to
  ``done``; any exception flips to ``failed`` with the contract's error envelope
  (``SUMO_FAILED`` with the stderr tail for SUMO failures, ``INTERNAL`` else).

Paths are resolved through ``app.api.projects`` (``data_root()``, ``_db_path()``,
``_project_dir()``), so ``ANDAR_DATA_DIR`` isolates a test or a demo deployment
from the real ``data/`` exactly as it does for the other routers. The data root
and database path are captured at submit time and used by the worker, so the job
writes where it was created even if the environment changes later.

Result files
------------
``GET /jobs/{job_id}`` inlines the result, but the row only stores a path. The
file written here is a small wrapper, so the later result/plan endpoints (Task
3.8) can list and replay jobs without re-running them::

    {
      "job_id": "j_...",
      "kind": "simulate" | "optimize",
      "project_id": "p_...",
      "created_at": "...",
      "result": { ... the contract result payload ... },
      "raw": null | [ ... per-period optimizer dicts ... ]
    }

``result`` is what the contract calls the job's result; ``raw`` is extra
machine detail (the optimizer keeps every candidate, every seed and the GEH
report there). ``inline_result`` is the only reader the API needs.

Function contract for job functions (``fn``)::

    fn(progress: Callable[[int, str], None]) -> dict | JobResult

``progress`` takes a 0..100 integer and a short step label. Returning a plain
dict means "this is the result payload"; returning `JobResult` adds the ``raw``
detail for the results file. A job function never touches the jobs table itself.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from app import config as cfg
from app import db
from app.api.projects import CODE_SUMO_FAILED, _db_path, data_root
from app.models.errors import CODE_INTERNAL, error_body
from app.sim.build_net import SumoError
from app.sim.run import SimRunError

logger = logging.getLogger(__name__)

# Job states that block a new submission for the same project (docs/api.md:
# "One active job per project").
ACTIVE_STATUSES = ("queued", "running")

# Layout of the data root (AGENTS.md §4): projects/<id>/results/<job id>.json.
PROJECTS_DIRNAME = "projects"
RESULTS_DIRNAME = "results"

# Failure messages. `SUMO_FAILED` is the contract's "SUMO exited nonzero; details
# carries the stderr tail"; `INTERNAL` covers everything unexpected.
MESSAGE_SUMO_FAILED = (
    "SUMO exited nonzero while running this job — see details for the stderr tail"
)
MESSAGE_INTERNAL = "the job failed with an internal error — see details"
MESSAGE_INTERRUPTED = (
    "interrupted by restart — the backend stopped while this job was running; "
    "submit it again"
)

# Exceptions whose stderr tail the contract exposes as SUMO_FAILED details.
_SUMO_EXCEPTIONS = (SumoError, SimRunError)

ProgressCallback = Callable[[int, str], None]


@dataclass
class JobResult:
    """A job's outcome: the contract payload plus optional raw detail.

    ``payload`` is what ``GET /jobs/{job_id}`` inlines (and what the results
    endpoints return); ``raw`` is stored next to it in the results file for
    callers that need the per-period optimizer dicts.
    """

    payload: dict
    raw: Any = None


class JobConflict(Exception):
    """Another job is already queued/running for this project (409 JOB_RUNNING)."""

    def __init__(self, job: dict):
        super().__init__(
            f"job {job['id']} is already {job['status']} for project "
            f"{job['project_id']}"
        )
        self.job = job


# --- Executor lifecycle -----------------------------------------------------

_executor: ThreadPoolExecutor | None = None
_executor_lock = threading.Lock()
# Guards the "is this project busy?" check and the insert, so two simultaneous
# requests cannot both queue a job (the check is cheap; the lock is never held
# while a worker runs).
_submit_lock = threading.Lock()


def cpu_workers() -> int:
    """Effective worker count: detect CPUs, never exceed them (AGENTS.md §11).

    Same rule and config cap as the ``cpu_workers`` field of ``/health``.
    """
    cpus = os.cpu_count() or 1
    return max(1, min(cpus - 1, cfg.MAX_WORKERS))


def _ensure_executor() -> ThreadPoolExecutor:
    """Create the worker pool on first use (startup, or the first submission)."""
    global _executor
    with _executor_lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(
                max_workers=cpu_workers(), thread_name_prefix="andar-job"
            )
        return _executor


def startup() -> None:
    """FastAPI lifespan startup: create the pool, fail interrupted rows.

    Called once per process. Marking pre-existing ``running`` rows failed is the
    contract's restart rule: a thread that died with the old process can never
    finish, and leaving the row ``running`` would block the project forever.
    """
    _ensure_executor()
    failed = fail_interrupted_jobs()
    if failed:
        logger.warning("marked %d interrupted job(s) as failed: %s", len(failed), failed)


def shutdown() -> None:
    """Release the pool on app shutdown (workers already gone are not awaited)."""
    global _executor
    with _executor_lock:
        if _executor is not None:
            _executor.shutdown(wait=False)
            _executor = None


# --- Job rows ---------------------------------------------------------------


def active_job(project_id: str, db_path=None) -> dict | None:
    """The project's queued/running job, or ``None`` when it is free."""
    for job in db.list_jobs(project_id, db_path):
        if job["status"] in ACTIVE_STATUSES:
            return job
    return None


def fail_interrupted_jobs(db_path=None) -> list[str]:
    """Mark every ``running`` row failed ("interrupted by restart"); return ids."""
    db_path = _db_path() if db_path is None else Path(db_path)
    failed: list[str] = []
    for job in db.list_jobs(None, db_path):
        if job["status"] != "running":
            continue
        db.update_job(
            job["id"],
            db_path,
            status="failed",
            step="failed",
            error_json=error_body(CODE_INTERNAL, MESSAGE_INTERRUPTED),
        )
        failed.append(job["id"])
    return failed


def submit_job(kind: str, project_id: str, fn: Callable[[ProgressCallback], Any]) -> dict:
    """Queue `fn` for this project and return the fresh ``queued`` job row.

    Raises `JobConflict` when the project already has a queued/running job
    (-> ``409 JOB_RUNNING``). The data root and database path are resolved now,
    so the worker writes to the store this request targeted.
    """
    db_path = _db_path()
    root = data_root()
    with _submit_lock:
        existing = active_job(project_id, db_path)
        if existing is not None:
            raise JobConflict(existing)
        job = db.insert_job(db_path, kind=kind, project_id=project_id)
    _ensure_executor().submit(
        _execute, job["id"], kind, project_id, fn, db_path, root
    )
    return job


def _execute(
    job_id: str,
    kind: str,
    project_id: str,
    fn: Callable[[ProgressCallback], Any],
    db_path: Path,
    root: Path,
) -> None:
    """Worker body: running -> fn(progress) -> persist result -> done | failed."""
    try:
        db.update_job(job_id, db_path, status="running", progress=0, step="starting")

        def progress(percent: int, step: str | None = None) -> None:
            fields: dict[str, Any] = {"progress": _percent(percent)}
            if step is not None:
                fields["step"] = step
            db.update_job(job_id, db_path, **fields)

        outcome = fn(progress)
        if isinstance(outcome, JobResult):
            payload, raw = outcome.payload, outcome.raw
        elif isinstance(outcome, dict):
            payload, raw = outcome, None
        else:
            raise TypeError(
                "a job function must return the result dict or a JobResult; got "
                f"{type(outcome).__name__}"
            )

        result_path = results_dir(project_id, root) / f"{job_id}.json"
        _write_json(
            result_path,
            {
                "job_id": job_id,
                "kind": kind,
                "project_id": project_id,
                "completed_at": _utc_now(),
                "result": payload,
                "raw": raw,
            },
        )
        db.update_job(
            job_id,
            db_path,
            status="done",
            progress=100,
            step="done",
            result_path=str(result_path),
        )
    except Exception as exc:  # noqa: BLE001 - a job must never stay "running"
        logger.error("job %s (%s) failed", job_id, kind, exc_info=exc)
        db.update_job(
            job_id,
            db_path,
            status="failed",
            step="failed",
            error_json=_failure_envelope(exc),
        )


def _percent(value) -> int:
    """Clamp a progress value into the contract's 0..100 integer range."""
    return max(0, min(100, int(value)))


def _failure_envelope(exc: BaseException) -> dict:
    """The contract error object stored in ``jobs.error_json``.

    A SUMO failure carries SUMO's own stderr tail (docs/api.md: "`SUMO_FAILED`
    carries the stderr tail"); anything else is an internal error with a plain
    message and no traceback in the payload.
    """
    if isinstance(exc, _SUMO_EXCEPTIONS):
        lines = [
            line for line in (exc.stderr_tail or "").splitlines() if line.strip()
        ]
        return error_body(
            CODE_SUMO_FAILED,
            MESSAGE_SUMO_FAILED,
            lines or ["(SUMO printed nothing on stderr)"],
        )
    return error_body(
        CODE_INTERNAL,
        MESSAGE_INTERNAL,
        [f"{type(exc).__name__}: {exc}"],
    )


# --- Result files -----------------------------------------------------------


def results_dir(project_id: str, root=None) -> Path:
    """``<data_root>/projects/<id>/results`` — one JSON file per finished job."""
    base = data_root() if root is None else Path(root)
    return base / PROJECTS_DIRNAME / project_id / RESULTS_DIRNAME


def load_result(result_path) -> dict:
    """Read one stored results file (the wrapper documented in the module doc)."""
    stored = json.loads(Path(result_path).read_text(encoding="utf-8"))
    if not isinstance(stored, dict) or "result" not in stored:
        raise ValueError(
            f"{result_path} is not an ANDAR results file (no 'result' object); "
            "delete it and re-run the job"
        )
    return stored


def inline_result(job: dict) -> dict | None:
    """The job's result payload for ``GET /jobs/{job_id}``; ``None`` until done."""
    if job.get("status") != "done" or not job.get("result_path"):
        return None
    return load_result(job["result_path"])["result"]


def _write_json(path: Path, payload: dict) -> None:
    """Write one JSON artefact as UTF-8 with LF newlines (same as the API)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _utc_now() -> str:
    """UTC ISO-8601 timestamp for the results file header."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
