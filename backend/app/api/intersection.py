"""Intersection curation endpoints: `GET`/`POST /projects/{id}/intersection`.

Implements the `docs/api.md` section using `app.sim.curation`:

* `GET` returns the stored curation, or a sensible default (the project's
  junction as centre, roles from edge direction) so the editor always opens
  with something, plus the kept `arms` and plain-language `warnings`.
* `POST` takes the FULL document (same replacement semantics as edits),
  validates it against the built network and stores it atomically.

When the set of kept entering arms changes, the stored demand is cleared and
the project goes back to ``network_ready``: its approach mapping was built for
the old arms. Renaming an arm or reordering phases does not clear anything.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app import db
from app.api.projects import _clear_demand, _db_path, _net_path, _project_dir
from app.models.errors import CODE_VALIDATION, error_response
from app.sim.curation import (
    Arm,
    EdgeCuration,
    Intersection,
    arms,
    intersection_path,
    kept_edges,
    load_or_default,
    save_intersection,
    validate_intersection,
)
from app.sim.network import load_net

router = APIRouter()

# Response note when the saved curation invalidated the stored demand.
NOTE_ARMS_CHANGED = (
    "kept entering arms changed — stored demand cleared; re-upload counts for "
    "the new arms"
)


# --- Schemas (docs/api.md "GET/POST /projects/{id}/intersection") -----------


class EdgeOut(BaseModel):
    """One edge of the stored curation document."""

    name: str | None
    role: Literal["entering", "exiting", "excluded"]


class IntersectionOut(BaseModel):
    """The curated intersection document exactly as stored."""

    center_junctions: list[str]
    edges: dict[str, EdgeOut]
    phase_order: list[str]


class ArmOut(BaseModel):
    """One kept arm touching the centre (docs/api.md `arms`)."""

    edge: str
    name: str | None
    role: Literal["entering", "exiting", "excluded"]
    lanes: int
    from_label: str | None


class IntersectionResponse(BaseModel):
    """`GET` body; `POST` adds a `note` when demand was cleared."""

    intersection: IntersectionOut
    arms: list[ArmOut]
    warnings: list[str]
    note: str | None = None


class EdgeBody(BaseModel):
    """One edge in a POST body."""

    name: str | None = None
    role: str


class IntersectionBody(BaseModel):
    """`POST` body: the full curation document."""

    center_junctions: list[str] = Field(default_factory=list)
    edges: dict[str, EdgeBody] = Field(default_factory=dict)
    phase_order: list[str] = Field(default_factory=list)


# --- Helpers ----------------------------------------------------------------


def _document_from_body(body: IntersectionBody) -> Intersection:
    return Intersection(
        center_junctions=tuple(body.center_junctions),
        edges={
            edge_id: EdgeCuration(name=entry.name, role=entry.role)
            for edge_id, entry in body.edges.items()
        },
        phase_order=tuple(body.phase_order),
    )


def _warnings(document: Intersection, arm_list: list[Arm]) -> list[str]:
    """Plain notes the editor shows (diagonal arms, no entering arm kept)."""
    warnings: list[str] = []
    entering = [arm for arm in arm_list if arm.role == "entering"]
    for arm in entering:
        if arm.from_label is None:
            warnings.append(
                f"arm {arm.edge_id} has no compass label (diagonal or unreadable) "
                f"— name it and use its name or 'edge:{arm.edge_id}' for demand"
            )
    if not entering:
        warnings.append(
            "no entering arm is kept — mark at least one arm as entering before "
            "uploading counts"
        )
    return warnings


def _payload(net, document: Intersection) -> dict:
    """The contract body shared by GET and POST (minus POST's note)."""
    arm_list = arms(document, net)
    return {
        "intersection": document.to_dict(),
        "arms": [
            {
                "edge": arm.edge_id,
                "name": arm.name,
                "role": arm.role,
                "lanes": arm.lanes,
                "from_label": arm.from_label,
            }
            for arm in arm_list
        ],
        "warnings": _warnings(document, arm_list),
    }


def _target(project_id: str) -> tuple[dict, Path, str]:
    """The project row, its net path and selected junction, or a 404."""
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
    return project, net_path, junction_id


def _read(project_id: str, net_path: Path, junction_id: str) -> dict:
    """Load the network and return the stored/default curation payload."""
    net = load_net(net_path)
    document = load_or_default(
        intersection_path(_project_dir(project_id)),
        net,
        center_junctions=junction_id,
    )
    return _payload(net, document)


def _store(
    project_id: str, net_path: Path, junction_id: str, document: Intersection
) -> dict:
    """Validate, store and (only when the entering set changed) clear demand."""
    net = load_net(net_path)
    validate_intersection(net, document)

    path = intersection_path(_project_dir(project_id))
    previous = load_or_default(path, net, center_junctions=junction_id)
    previous_entering = set(kept_edges(previous, net).entering)
    new_entering = set(kept_edges(document, net).entering)

    save_intersection(path, document)

    note = None
    if new_entering != previous_entering:
        _clear_demand(project_id)
        updated = db.update_project(project_id, _db_path(), status="network_ready")
        if updated is None:  # cannot happen: the row was read moments ago
            raise HTTPException(
                status_code=404, detail=f"no project has the id {project_id!r}"
            )
        note = NOTE_ARMS_CHANGED

    payload = _payload(net, document)
    payload["note"] = note
    return payload


# --- Endpoints --------------------------------------------------------------


@router.get(
    "/projects/{project_id}/intersection",
    response_model=IntersectionResponse,
    response_model_exclude={"note"},
    tags=["intersection"],
)
async def get_intersection(project_id: str):
    """The stored curation (or a default) plus kept arms and warnings."""
    _project, net_path, junction_id = _target(project_id)
    return await run_in_threadpool(_read, project_id, net_path, junction_id)


@router.post(
    "/projects/{project_id}/intersection",
    response_model=IntersectionResponse,
    tags=["intersection"],
)
async def save_intersection_document(project_id: str, body: IntersectionBody):
    """Validate and store the FULL curation; 400 VALIDATION when it breaks a rule."""
    _project, net_path, junction_id = _target(project_id)
    document = _document_from_body(body)
    try:
        return await run_in_threadpool(
            _store, project_id, net_path, junction_id, document
        )
    except ValueError as exc:
        return error_response(400, CODE_VALIDATION, str(exc))
