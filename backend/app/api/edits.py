"""Network-edit endpoints: `GET`/`POST /projects/{id}/network/edits` (Task 3.5).

The contract (docs/api.md) makes the edit list the **complete** description of
the network: the client posts the whole ops list every time, `[]` means "back to
the OSM base", and the backend replays it on the untouched plain base. That is
what makes edits reproducible (AGENTS.md section 8) and why there is no partial
delta endpoint.

File layout for one project::

    net/plain/base.{nod,edg,con,tll,typ}.xml  # immutable OSM-derived base
    net/base.{nod,edg,con,tll,typ}.xml        # base + stored ops (the plain
                                              #   network behind net.net.xml)
    net/net.net.xml                           # the built, validated network
    net/network_state.json                    # {"network_version": N, "ops": [...]}

`net/plain/base` is never written. Applying an edit copies it into a scratch
directory (`app.sim.netedit.apply_ops`), rebuilds with netconvert, and only after
that rebuild succeeds are the new net, the applied plain files and the bumped
state published. A failed edit therefore leaves the previous valid network
exactly as it was — the 400 response says `valid: false` and carries the plain
error plus any netconvert lines.

`network_state.json` is also what `GET /projects/{id}/network` reads for its
`network_version` (Task 3.4). It is absent for a freshly built project, which
means version 1 with no ops.

One process-wide lock serialises the read-modify-write of the version and the
publish step. SQLite is not involved (the version lives in that JSON file), and
two simultaneous edits of one project are a user error anyway; the lock simply
makes the stored list and the net file always agree.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Annotated, Literal, Union

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app import db
from app.api.network import NETWORK_STATE_REL, network_version
from app.api.projects import Project, _db_path, _net_path, _project_dir
from app.models.errors import error_response
from app.sim import netedit
from app.sim.build_net import PLAIN_SUFFIXES, SumoError, rebuild_from_plain

logger = logging.getLogger(__name__)

router = APIRouter()

# The immutable OSM-derived plain base (written by Task 3.3) and the plain files
# that produced the current net. Both are prefixes, not files.
BASE_PLAIN_REL = Path("net") / "plain" / "base"
APPLIED_PLAIN_REL = Path("net") / "base"

# Envelope code for a rejected edit (docs/api.md, "POST .../network/edits").
CODE_EDIT_FAILED = "EDIT_FAILED"


# --- Schemas (docs/api.md "Core schemas": EditOp) ---------------------------


class SetLaneCountOp(BaseModel):
    """`set_lane_count`: rewrite an edge's `numLanes`."""

    op: Literal["set_lane_count"]
    edge_id: str = Field(min_length=1)
    count: int = Field(ge=netedit.LANE_COUNT_MIN, le=netedit.LANE_COUNT_MAX)


class SetSpeedOp(BaseModel):
    """`set_speed`: rewrite an edge's speed limit, in km/h."""

    op: Literal["set_speed"]
    edge_id: str = Field(min_length=1)
    speed_kmh: float = Field(ge=netedit.SPEED_KMH_MIN, le=netedit.SPEED_KMH_MAX)


class ToggleOneWayOp(BaseModel):
    """`toggle_one_way`: flip a street between one-way and two-way."""

    op: Literal["toggle_one_way"]
    edge_id: str = Field(min_length=1)


class SetTurnPermissionOp(BaseModel):
    """`set_turn_permission`: ban (or, as a no-op, re-allow) one movement."""

    op: Literal["set_turn_permission"]
    from_edge: str = Field(min_length=1)
    to_edge: str = Field(min_length=1)
    allowed: bool


class SetJunctionTypeOp(BaseModel):
    """`set_junction_type`: signalize a junction, or drop it to priority."""

    op: Literal["set_junction_type"]
    junction_id: str = Field(min_length=1)
    jtype: Literal["traffic_light", "priority", "unregulated"]


# Discriminated on `op`, so a body naming an unknown op or carrying the wrong
# fields is a 400 VALIDATION from the shared handler — never a half-applied edit.
EditOp = Annotated[
    Union[
        SetLaneCountOp,
        SetSpeedOp,
        ToggleOneWayOp,
        SetTurnPermissionOp,
        SetJunctionTypeOp,
    ],
    Field(discriminator="op"),
]


class EditsBody(BaseModel):
    """`POST` body: the full ops list, in application order."""

    ops: list[EditOp]


class EditFailure(BaseModel):
    """One rejected edit, in the contract's `errors` shape."""

    code: str = CODE_EDIT_FAILED
    message: str
    details: list[str] = Field(default_factory=list)


class EditsApplied(BaseModel):
    """`200` response: the project, the new version and any human notes."""

    project: Project
    network_version: int
    valid: bool = True
    errors: list[EditFailure] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class EditsState(BaseModel):
    """`GET` response: the stored ops list and the version they produced."""

    ops: list[EditOp]
    network_version: int


# --- State file -------------------------------------------------------------

# Serialises read-version -> rebuild -> publish -> write-state inside this
# process, so the stored ops list and net.net.xml can never disagree.
_EDIT_LOCK = threading.Lock()


def _state_path(project_id: str) -> Path:
    """`net/network_state.json` of one project (same file Task 3.4 reads)."""
    return _project_dir(project_id) / NETWORK_STATE_REL


def _read_state(project_id: str) -> dict:
    """The stored state, or `{}` when missing — a corrupt file is logged, not guessed."""
    path = _state_path(project_id)
    if not path.exists():
        return {}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("cannot read %s (%s); treating it as empty", path, exc)
        return {}
    return state if isinstance(state, dict) else {}


def _replace_file(source: Path, destination: Path) -> None:
    """Copy `source` over `destination` through a temp name (no half-written net)."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = destination.with_name(destination.name + ".tmp")
    shutil.copy2(source, staging)
    os.replace(staging, destination)


def _write_state(project_id: str, state: dict) -> None:
    """Write `network_state.json` atomically, with LF endings and UTF-8."""
    path = _state_path(project_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(path.name + ".tmp")
    staging.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(staging, path)


# --- Apply / publish --------------------------------------------------------


def _publish_network(project_id: str, ops: list[dict]) -> tuple[int, list[str]]:
    """Apply `ops` to a copy of the base, rebuild, and publish only on success.

    Blocking work: plain-file copies plus two netconvert runs at most. Raises
    `netedit.EditError` for a bad op and `SumoError` when the edited network does
    not build; in both cases nothing under `<project>/net/` has been touched yet.
    """
    project_dir = _project_dir(project_id)
    base_prefix = project_dir / BASE_PLAIN_REL
    net_dir = project_dir / "net"

    with _EDIT_LOCK:
        scratch = Path(tempfile.mkdtemp(prefix="andar-netedit-"))
        try:
            workdir = scratch / "work"
            notes = netedit.apply_ops(base_prefix, workdir, ops)

            work_prefix = workdir / base_prefix.name
            rebuilt_net = scratch / "net.net.xml"
            rebuild_from_plain(work_prefix, rebuilt_net)

            version = network_version(project_id) + 1

            # Publish: net first (the file every other endpoint reads), then the
            # plain files behind it, then the state that names them.
            _replace_file(rebuilt_net, _net_path(project_id))
            for suffix in PLAIN_SUFFIXES:
                source = Path(f"{work_prefix}.{suffix}.xml")
                if source.exists():
                    _replace_file(
                        source, net_dir / f"{APPLIED_PLAIN_REL.name}.{suffix}.xml"
                    )
            _write_state(
                project_id, {"network_version": version, "ops": ops}
            )
            return version, notes
        finally:
            shutil.rmtree(scratch, ignore_errors=True)


def _netconvert_details(exc: SumoError) -> list[str]:
    """The netconvert stderr tail, one detail line per non-empty line."""
    lines = [line for line in exc.stderr_tail.splitlines() if line.strip()]
    return lines or ["(netconvert printed nothing on stderr)"]


def _failure(message: str, details: list[str] | None = None) -> JSONResponse:
    """`400` with `valid: false` and the EDIT_FAILED entries (docs/api.md).

    The previous valid network stays on disk; this body is the only thing that
    changes, so the editor can keep showing the map it already has.
    """
    return JSONResponse(
        status_code=400,
        content={
            "valid": False,
            "errors": [
                {
                    "code": CODE_EDIT_FAILED,
                    "message": message,
                    "details": list(details or []),
                }
            ],
        },
    )


def _require_project(project_id: str) -> dict:
    """The project row, or a 404 (rendered by `app.main` as NOT_FOUND)."""
    project = db.get_project(project_id, _db_path())
    if project is None:
        raise HTTPException(
            status_code=404, detail=f"no project has the id {project_id!r}"
        )
    return project


# --- Endpoints --------------------------------------------------------------


@router.post(
    "/projects/{project_id}/network/edits",
    response_model=EditsApplied,
    tags=["network"],
)
async def apply_network_edits(project_id: str, body: EditsBody):
    """Replace the network's edit list and rebuild it (docs/api.md).

    The body is the complete list, not a delta; `{"ops": []}` returns to the OSM
    base. A bad op or an unbuildable result is a 400 with `valid: false` and the
    previous network untouched.
    """
    _require_project(project_id)

    base_prefix = _project_dir(project_id) / BASE_PLAIN_REL
    if not _net_path(project_id).exists() or not Path(
        f"{base_prefix}.edg.xml"
    ).exists():
        raise HTTPException(
            status_code=404,
            detail=f"project {project_id!r} has no built network yet",
        )

    ops = [op.model_dump(mode="json") for op in body.ops]
    try:
        version, notes = await run_in_threadpool(
            _publish_network, project_id, ops
        )
    except netedit.EditError as exc:
        return _failure(exc.message, exc.details)
    except SumoError as exc:
        return _failure(
            "the edited network did not build — netconvert rejected these edits",
            _netconvert_details(exc),
        )

    project = db.get_project(project_id, _db_path())
    if project is None:  # cannot happen: checked above and never deleted
        return error_response(
            404, "NOT_FOUND", f"no project has the id {project_id!r}"
        )

    return EditsApplied(
        project=Project.model_validate(project),
        network_version=version,
        valid=True,
        errors=[],
        notes=notes,
    )


@router.get(
    "/projects/{project_id}/network/edits",
    response_model=EditsState,
    tags=["network"],
)
async def get_network_edits(project_id: str):
    """The stored ops list and the version it produced (empty/1 before any edit)."""
    _require_project(project_id)

    state = _read_state(project_id)
    ops = state.get("ops")
    if not isinstance(ops, list):
        ops = []
    return EditsState(ops=ops, network_version=network_version(project_id))
