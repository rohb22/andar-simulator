"""Phase-plan endpoints: `GET`/`POST /projects/{id}/phases` (addendum Task P.1).

Implements the `docs/api.md` sections exactly, using `app.optimize.phases`:

* `GET` returns the stored plan when `<project>/net/phases.json` exists,
  otherwise the per-approach default (`source: "default"`), plus `unassigned`
  movements and plain-language `warnings`.
* `POST` takes the FULL phase list, validates it against the target junction's
  real movements (one approach per phase; unknown movements are listed back)
  and only then stores it. A rejected body leaves the previous plan untouched.

A project whose network is not built yet is a 404 here, like
`GET /projects/{id}/network` (the contract lists only 404 for these endpoints).
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app import db
from app.api.projects import _db_path, _net_path, _project_dir
from app.models.errors import CODE_VALIDATION, error_response
from app.optimize.phases import (
    Phase,
    PhasePlan,
    PhaseValidationError,
    default_phases,
    load_phases,
    phases_path,
    plan_from_phases,
    save_phases,
    validate_phases,
)
from app.sim.curation import intersection_path, load_or_default
from app.sim.network import load_net

router = APIRouter()


# --- Schemas (docs/api.md "GET/POST /projects/{id}/phases") -----------------


class PhaseOut(BaseModel):
    """One phase of the stored/default plan."""

    id: str
    name: str
    movements: list[list[str]]


class PhaseIn(BaseModel):
    """One phase in a POST body; the full list replaces the stored plan."""

    id: str = Field(min_length=1)
    name: str
    movements: list[tuple[str, str]] = Field(default_factory=list)


class PhasePlanBody(BaseModel):
    """`POST /projects/{id}/phases` body."""

    phases: list[PhaseIn]


class PhasesResponse(BaseModel):
    """`GET`/`POST /projects/{id}/phases` response."""

    phases: list[PhaseOut]
    source: Literal["stored", "default"]
    unassigned: list[list[str]]
    warnings: list[str]


def _phase_out(phase: Phase) -> PhaseOut:
    return PhaseOut(
        id=phase.id,
        name=phase.name,
        movements=[list(movement) for movement in phase.movements],
    )


def _response(plan: PhasePlan) -> PhasesResponse:
    return PhasesResponse(
        phases=[_phase_out(phase) for phase in plan.phases],
        source=plan.source,
        unassigned=[list(movement) for movement in plan.unassigned],
        warnings=list(plan.warnings),
    )


# --- Blocking work ----------------------------------------------------------


def _plan_path(project_id: str) -> Path:
    return phases_path(_project_dir(project_id))


def _stored_or_default(
    net_path: Path, junction_id: str, path: Path, project_dir: Path
) -> PhasePlan:
    """Read the stored plan (or build the default) for an already-built network.

    The default derives from the stored intersection curation (Task C.2), so a
    named/reordered/excluded arm shows up here exactly as the optimizer and the
    demand path will see it. A stored plan is the human's own list, returned as
    posted (its validation rules are unchanged).
    """
    net = load_net(net_path)
    stored = load_phases(path)
    if stored is None:
        document = load_or_default(
            intersection_path(project_dir),
            net,
            center_junctions=junction_id,
        )
        return default_phases(net, junction_id, document=document)
    return plan_from_phases(net, junction_id, stored, source="stored")


def _validate_and_store(
    net_path: Path, junction_id: str, path: Path, phases: list[Phase]
) -> PhasePlan:
    """Validate the full list, store it, and return the stored plan payload."""
    net = load_net(net_path)
    validate_phases(net, junction_id, phases)
    save_phases(path, phases)
    return plan_from_phases(net, junction_id, phases, source="stored")


def _network_target(project_id: str) -> tuple[str, Path]:
    """The target junction id and its net path, or a 404.

    The project row is looked up too: an unknown project is a 404 even when a
    stray folder happens to exist in the data root.
    """
    project = db.get_project(project_id, _db_path())
    if project is None:
        raise HTTPException(
            status_code=404, detail=f"no project has the id {project_id!r}"
        )

    junction_id = project["junction_id"]
    net_path = _net_path(project_id)
    if junction_id is None or not net_path.exists():
        raise HTTPException(
            status_code=404,
            detail=f"project {project_id!r} has no built network yet",
        )
    return junction_id, net_path


# --- Endpoints --------------------------------------------------------------


@router.get(
    "/projects/{project_id}/phases",
    response_model=PhasesResponse,
    tags=["phases"],
)
async def get_phases(project_id: str):
    """The stored phase plan, or the per-approach default (docs/api.md)."""
    junction_id, net_path = _network_target(project_id)
    plan = await run_in_threadpool(
        _stored_or_default,
        net_path,
        junction_id,
        _plan_path(project_id),
        _project_dir(project_id),
    )
    return _response(plan)


@router.post(
    "/projects/{project_id}/phases",
    response_model=PhasesResponse,
    tags=["phases"],
)
async def save_phase_plan(project_id: str, body: PhasePlanBody):
    """Validate and store the FULL phase list; 400 VALIDATION when it breaks a rule."""
    junction_id, net_path = _network_target(project_id)
    phases = [
        Phase(id=item.id, name=item.name, movements=tuple(item.movements))
        for item in body.phases
    ]

    try:
        plan = await run_in_threadpool(
            _validate_and_store, net_path, junction_id, _plan_path(project_id), phases
        )
    except PhaseValidationError as exc:
        return error_response(
            400, CODE_VALIDATION, str(exc), exc.details
        )

    return _response(plan)
