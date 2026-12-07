"""Result and recommendation endpoints (Phase 3 Task 3.8).

Implements `GET /projects/{id}/results`, `GET /projects/{id}/results/{result_id}`
and `GET /projects/{id}/plans` from `docs/api.md`.

Everything here is a *reader*. A finished job already wrote its payload to
``<data_root>/projects/<id>/results/<job_id>.json`` (Task 3.7, the wrapper
documented in `app.jobs.runner`), so these endpoints only join that file with
its `jobs` row — they never re-run a simulation and never recompute a plan.

Two consequences worth knowing:

* **The result id is the job id.** A result file is named after the job that
  produced it, so ``<job_id>`` is the only id an operator can see on disk; a
  second identifier would be a second source of truth for the same object.
* **Ordering comes from the jobs table**, not from the filesystem: the row's
  ``created_at`` is the submission time and is what "newest" means in the
  contract. A file whose job row is missing or not ``done`` is not listed
  (it is not a result the API ever handed out).

The ``plans`` endpoint returns the *latest optimize result as a whole*, so the
plans it returns all come from one run and carry that run's `generated_at`.
Mixing periods from different runs would silently present a scheme that was
never evaluated together.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from app import db
from app.api.projects import _db_path, _not_found
from app.jobs import runner as job_runner
from app.models.errors import CODE_NOT_FOUND, error_response

router = APIRouter()

# docs/api.md `GET /projects/{id}/plans`: every plan is a simulated estimate,
# and the response must say so (AGENTS.md §9). Verbatim, em dash included.
PLANS_NOTE = "simulated estimates — validate with field observations"

# Plain message for the plans endpoint when no optimization has run (docs/api.md).
MESSAGE_NO_OPTIMIZATION = "no optimization has run yet"


# --- Schemas (docs/api.md "Core schemas") -----------------------------------


class ResultSummary(BaseModel):
    """One row of `GET /projects/{id}/results`.

    ``kind`` is the job kind that produced the result; ``periods`` is the
    periods the payload covers (an optimize result carries its plan periods, a
    simulate result its single ``period_id``).
    """

    id: str
    kind: Literal["simulate", "optimize"]
    created_at: datetime
    periods: list[str]


class ResultsResponse(BaseModel):
    """`GET /projects/{id}/results` response, newest first."""

    results: list[ResultSummary]


class PlansResponse(BaseModel):
    """`GET /projects/{id}/plans` response.

    ``plans`` holds the stored `PlanOutput` objects verbatim (they are generated
    and typed by `app.plans.generate`, Task 2.14); re-validating them here could
    only reject a payload the optimizer itself produced.
    """

    generated_at: datetime
    plans: list[dict]
    note: str


# --- Readers ----------------------------------------------------------------


def _result_rows(project_id: str) -> list[dict]:
    """Finished jobs of one project whose results file is on disk, newest first.

    ``db.list_jobs`` returns rows oldest-first with the id as a same-second
    tie-break, so reversing it yields "newest first" with that tie-break kept.
    """
    rows = [
        job
        for job in db.list_jobs(project_id, _db_path())
        if job.get("status") == "done"
        and job.get("result_path")
        and Path(job["result_path"]).is_file()
    ]
    return list(reversed(rows))


def _result_row(project_id: str, result_id: str) -> dict | None:
    """The project's finished job for one result id, or ``None``."""
    job = db.get_job(result_id, _db_path())
    if (
        job is None
        or job.get("project_id") != project_id
        or job.get("status") != "done"
        or not job.get("result_path")
        or not Path(job["result_path"]).is_file()
    ):
        return None
    return job


def _payload(row: dict) -> dict:
    """The result payload stored next to one job row."""
    return job_runner.load_result(row["result_path"])["result"]


def _periods(kind: str, payload: dict) -> list[str]:
    """The period ids a payload covers (optimize: its plans, simulate: one)."""
    if kind == "optimize":
        return [
            str(plan["period_id"])
            for plan in payload.get("periods") or []
            if plan.get("period_id")
        ]
    period_id = payload.get("period_id")
    return [str(period_id)] if period_id else []


def _not_found_result(project_id: str, result_id: str):
    """404 in the shared envelope for an unknown (or wrong-project) result id."""
    return error_response(
        404,
        CODE_NOT_FOUND,
        f"no result has the id {result_id!r} for project {project_id!r}",
    )


def _generated_at(plans: list[dict], row: dict) -> str:
    """When the recommendations were produced.

    All plans of one optimize result share the ``generated_at`` that
    `plans_payload` stamped them with; falling back to the job's ``created_at``
    covers a stored payload that predates that field (and the empty case).
    """
    stamps = {
        str(plan["generated_at"]) for plan in plans if plan.get("generated_at")
    }
    if len(stamps) == 1:
        return stamps.pop()
    return row["created_at"]


# --- Endpoints --------------------------------------------------------------


@router.get(
    "/projects/{project_id}/results",
    response_model=ResultsResponse,
    tags=["results"],
)
def list_results(project_id: str):
    """Every persisted result of the project, newest first (docs/api.md)."""
    if db.get_project(project_id, _db_path()) is None:
        return _not_found(project_id)

    summaries = []
    for row in _result_rows(project_id):
        payload = _payload(row)
        summaries.append(
            {
                "id": row["id"],
                "kind": row["kind"],
                "created_at": row["created_at"],
                "periods": _periods(row["kind"], payload),
            }
        )
    return ResultsResponse.model_validate({"results": summaries})


@router.get("/projects/{project_id}/results/{result_id}", tags=["results"])
def get_result(project_id: str, result_id: str) -> dict:
    """One stored result payload, verbatim (docs/api.md); unknown ids are 404."""
    if db.get_project(project_id, _db_path()) is None:
        return _not_found(project_id)

    row = _result_row(project_id, result_id)
    if row is None:
        return _not_found_result(project_id, result_id)
    return _payload(row)


@router.get(
    "/projects/{project_id}/plans",
    response_model=PlansResponse,
    tags=["results"],
)
def get_plans(project_id: str):
    """The latest optimize result's plans plus the contract's simulated-estimate note.

    ``404`` when no optimization has run yet (docs/api.md). An optimize result
    that produced no plans (every requested period was ``no_data``) is still a
    run, so it answers ``200`` with an empty list rather than pretending the
    tool has never been asked.
    """
    if db.get_project(project_id, _db_path()) is None:
        return _not_found(project_id)

    latest = next(
        (row for row in _result_rows(project_id) if row["kind"] == "optimize"),
        None,
    )
    if latest is None:
        return error_response(404, CODE_NOT_FOUND, MESSAGE_NO_OPTIMIZATION)

    payload = _payload(latest)
    plans = payload.get("periods") or []
    return PlansResponse.model_validate(
        {
            "generated_at": _generated_at(plans, latest),
            "plans": plans,
            "note": PLANS_NOTE,
        }
    )
