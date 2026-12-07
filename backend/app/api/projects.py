"""Project endpoints: create, list, detail, target-junction selection and delete.

Task 3.3, implementing the `POST /projects`, `POST /projects/{id}/junction`,
`GET /projects`, `GET /projects/{id}` and `DELETE /projects/{id}` sections of
`docs/api.md` exactly.

Data layout (AGENTS.md §4). Everything a project owns lives under one folder::

    <data_root>/app.db                        # SQLite rows (Task 3.2)
    <data_root>/projects/<id>/osm/raw.osm.xml # the OSM input (newlines as LF)
    <data_root>/projects/<id>/net/net.net.xml # the built SUMO network
    <data_root>/projects/<id>/net/plain/base.*.xml  # editable plain base (3.5)

``data_root()`` resolves ``ANDAR_DATA_DIR`` at call time (default
``config.DATA_DIR``). Tests and alternate deployments point it at a scratch
folder, so the real ``data/`` is never written; resolving per call — rather
than caching at import — is what makes that override work under pytest.

Both creation routes share one pipeline: raw OSM -> `build_from_osm` ->
`rank_junctions` -> persist the top junction with status ``network_ready``. A
project row is created first because its id names the folder; if netconvert
then fails, the row stays ``new`` with no junction (the response is a 500
`SUMO_FAILED`, and the raw OSM stays on disk for debugging — no network is
faked and no id is invented).
"""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from starlette.concurrency import run_in_threadpool

from app import config as cfg
from app import db
from app.models.errors import CODE_VALIDATION, MESSAGE_INVALID_BODY, error_response
from app.sim import osm_fetch
from app.sim.build_net import SumoError, build_from_osm
from app.sim.network import load_net

router = APIRouter()

# Environment variable that relocates the whole data root (tests, deployments).
DATA_DIR_ENV = "ANDAR_DATA_DIR"

# Envelope codes this router raises itself (docs/api.md, "Error envelope").
# VALIDATION/INTERNAL come from `app.models.errors`; the rest belong to this
# endpoint group, so later routers import them from here if they need the same.
CODE_NOT_FOUND = "NOT_FOUND"
CODE_SUMO_FAILED = "SUMO_FAILED"
CODE_JOB_RUNNING = "JOB_RUNNING"

# Job statuses that mean work is still in flight for the project, so deleting
# its folder underneath them would break the run (docs/api.md, DELETE).
ACTIVE_JOB_STATUSES = ("queued", "running")

# Names of the files a project owns, relative to its folder.
RAW_OSM_REL = Path("osm") / "raw.osm.xml"
NET_DIR_REL = Path("net")
NET_FILE_NAME = "net.net.xml"

# Files under `<project>/demand/` written by the demand upload (Task 3.6). The
# approach/turn labels inside them belong to the target junction, so a junction
# switch cannot keep them.
DEMAND_ARTEFACTS = ("counts.csv", "counts.json", "upload_meta.json", "summary.json")

# Response note when a junction switch invalidated the stored demand.
NOTE_JUNCTION_CHANGED = (
    "target junction changed — demand cleared; re-upload counts for the new junction"
)


# --- Schemas (docs/api.md "Core schemas") -----------------------------------


class BBox(BaseModel):
    """The contract's bounding box, in lon/lat degrees."""

    min_lon: float
    min_lat: float
    max_lon: float
    max_lat: float

    @model_validator(mode="after")
    def _check_order(self) -> "BBox":
        if self.max_lon <= self.min_lon or self.max_lat <= self.min_lat:
            raise ValueError("max_lon/max_lat must be greater than min_lon/min_lat")
        return self


class ProjectCreateBody(BaseModel):
    """JSON body of `POST /projects` (the bbox route)."""

    name: str = Field(min_length=1)
    bbox: BBox

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("name must not be blank")
        return cleaned


class JunctionSelectBody(BaseModel):
    """JSON body of `POST /projects/{id}/junction`."""

    junction_id: str = Field(min_length=1)


class Project(BaseModel):
    """One project row (docs/api.md `Project`)."""

    id: str
    name: str
    source: Literal["bbox", "osm_file"]
    created_at: datetime
    junction_id: str | None
    status: Literal["new", "network_ready", "demand_ready"]


class JunctionCandidate(BaseModel):
    """A possible target junction of the built network."""

    id: str
    label: str
    incoming_edges: int
    junction_type: str


class ProjectCreated(BaseModel):
    """`201` response of `POST /projects`."""

    project: Project
    junction_candidates: list[JunctionCandidate]


class ProjectResponse(BaseModel):
    """`{"project": Project}` — detail and junction-select responses."""

    project: Project


class ProjectSwitched(BaseModel):
    """`200` body of `POST /projects/{id}/junction` (docs/api.md).

    ``note`` is present only when the switch changed the junction and therefore
    cleared the stored demand; a switch to the already-selected junction is a
    no-op and returns no note.
    """

    project: Project
    note: str | None = None


class ProjectList(BaseModel):
    """`GET /projects` response."""

    projects: list[Project]


# --- Path resolution --------------------------------------------------------


def data_root() -> Path:
    """Root of all project data: ``ANDAR_DATA_DIR`` when set, else config's."""
    override = os.environ.get(DATA_DIR_ENV, "").strip()
    return Path(override) if override else Path(cfg.DATA_DIR)


def _db_path() -> Path:
    """The project store that belongs to the active data root."""
    return data_root() / "app.db"


def _project_dir(project_id: str) -> Path:
    """Folder that owns one project's files."""
    return data_root() / "projects" / project_id


def _net_path(project_id: str) -> Path:
    """The built `.net.xml` of one project (may not exist yet)."""
    return _project_dir(project_id) / NET_DIR_REL / NET_FILE_NAME


def _clear_demand(project_id: str) -> list[str]:
    """Delete the stored demand files; return the names actually removed.

    The uploaded counts are expanded against the *selected* junction's
    approach/turn labels, so they cannot survive a switch to another junction.
    Missing files are not an error: a project with no upload simply has nothing
    to clear. The project row's status is reset by the caller.
    """
    demand_dir = _project_dir(project_id) / "demand"
    removed: list[str] = []
    for name in DEMAND_ARTEFACTS:
        path = demand_dir / name
        if path.is_file():
            path.unlink()
            removed.append(name)
    return removed


# --- Error helpers ----------------------------------------------------------


def _not_found(project_id: str) -> JSONResponse:
    """404 in the contract envelope for an unknown project id."""
    return error_response(404, CODE_NOT_FOUND, f"no project has the id {project_id!r}")


def _invalid(message: str, details: list[str] | None = None) -> JSONResponse:
    """400 VALIDATION in the contract envelope."""
    return error_response(400, CODE_VALIDATION, message, details)


def _validation_details(exc: ValidationError) -> list[str]:
    """Render pydantic errors as ``location: message`` lines, like `main` does."""
    details: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ()))
        message = str(error.get("msg", "invalid value"))
        details.append(f"{location}: {message}" if location else message)
    return details


def _sumo_details(exc: SumoError) -> list[str]:
    """The netconvert stderr tail, one line per detail (docs/api.md SUMO_FAILED)."""
    lines = [line for line in exc.stderr_tail.splitlines() if line.strip()]
    return lines or ["(netconvert printed nothing on stderr)"]


# --- Network inspection -----------------------------------------------------


class NoIntersectionError(Exception):
    """No junction in the built network has at least two incoming arms.

    The message is user-facing, so it says what to do next.
    """


def _incoming_edges(node) -> list:
    """Real incoming edges of a node (internal ``:`` edges are geometry only)."""
    return [edge for edge in node.getIncoming() if not edge.getID().startswith(":")]


def _junction_label(junction_id: str, incoming: list) -> str:
    """Human label: the arm names if the OSM data has them, else the node id."""
    names: list[str] = []
    for edge in sorted(incoming, key=lambda item: item.getID()):
        name = (edge.getName() or "").strip()
        if name and name not in names:
            names.append(name)
    if names:
        return " / ".join(names)
    return f"junction {junction_id} ({len(incoming)} approaches)"


def rank_junctions(net) -> list[dict]:
    """Every intersection of `net`, most incoming edges first.

    A target junction needs at least ``config.JUNCTION_MIN_INCOMING`` arms: a
    dead end (1 incoming) has no turn movements and cannot be the unit of work
    (AGENTS.md §1). Ties are broken by id so the ranking is deterministic.
    """
    candidates: list[dict] = []
    for node in net.getNodes():
        junction_id = node.getID()
        if junction_id.startswith(":"):
            continue
        incoming = _incoming_edges(node)
        if len(incoming) < cfg.JUNCTION_MIN_INCOMING:
            continue
        candidates.append(
            {
                "id": junction_id,
                "label": _junction_label(junction_id, incoming),
                "incoming_edges": len(incoming),
                "junction_type": str(node.getType()),
            }
        )

    candidates.sort(
        key=lambda candidate: (-candidate["incoming_edges"], candidate["id"])
    )
    return candidates


def _rank_from_net(net_path: Path) -> list[dict]:
    """Load a `.net.xml` with sumolib and rank its junctions."""
    return rank_junctions(load_net(net_path))


# --- Creation pipeline ------------------------------------------------------


def _looks_like_osm_xml(osm_text: str) -> bool:
    """Cheap guard before netconvert: the payload must be an OSM XML document."""
    return "<osm" in osm_text


def _normalise_newlines(text: str) -> str:
    """Store OSM text with LF endings, whatever the upload/browser used.

    Without this, a CRLF upload on Windows would be written as CRCRLF (text
    mode translates ``\\n``) and the stored "raw" file would no longer parse as
    the same document.
    """
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _build_project(*, name: str, source: str, osm_text: str) -> dict:
    """Persist the raw OSM, build the network and select the target junction.

    Blocking work (file IO plus netconvert); the endpoint runs it in a worker
    thread so the event loop keeps serving requests. Returns the response
    payload with plain dicts; the caller validates it into `ProjectCreated`.
    """
    project = db.create_project(_db_path(), name=name, source=source)
    project_dir = _project_dir(project["id"])

    raw_osm = project_dir / RAW_OSM_REL
    raw_osm.parent.mkdir(parents=True, exist_ok=True)
    raw_osm.write_text(
        _normalise_newlines(osm_text), encoding="utf-8", newline="\n"
    )

    # `net/plain/base` becomes `<project>/net/plain/base.nod.xml` etc. — the
    # editable base that network edits replay on top of (Task 3.5).
    net_dir = project_dir / NET_DIR_REL
    net_path = build_from_osm(raw_osm, net_dir, net_dir / "plain" / "base")

    candidates = _rank_from_net(net_path)
    if not candidates:
        raise NoIntersectionError(
            "the downloaded area contains no junction with at least "
            f"{cfg.JUNCTION_MIN_INCOMING} incoming roads — select a smaller box "
            "centred on one intersection"
        )

    top = candidates[0]
    updated = db.update_project(
        project["id"],
        _db_path(),
        junction_id=top["id"],
        status="network_ready",
    )
    if updated is None:  # cannot happen: the row was just created
        raise RuntimeError(f"project {project['id']!r} disappeared during creation")

    return {
        "project": updated,
        "junction_candidates": candidates[: cfg.JUNCTION_CANDIDATES_MAX],
    }


def _parse_json_body(payload) -> tuple[ProjectCreateBody | None, JSONResponse | None]:
    """Validate the JSON create body; return either the model or a 400 envelope."""
    try:
        body = ProjectCreateBody.model_validate(payload)
    except ValidationError as exc:
        return None, _invalid(MESSAGE_INVALID_BODY, _validation_details(exc))
    return body, None


# --- Endpoints --------------------------------------------------------------


@router.post(
    "/projects",
    response_model=ProjectCreated,
    status_code=201,
    tags=["projects"],
)
async def create_project(request: Request):
    """Create one intersection project from a bbox (Overpass) or an OSM upload.

    The two routes share this path, so the body is read by hand and branched on
    the request's media type: FastAPI cannot declare a JSON model and a multipart
    form on the same operation.
    """
    media_type = request.headers.get("content-type", "").split(";")[0].strip().lower()

    if media_type == "application/json":
        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            return _invalid(
                MESSAGE_INVALID_BODY, ["body: the request body is not valid JSON"]
            )
        body, error = _parse_json_body(payload)
        if error is not None:
            return error

        bbox = (
            body.bbox.min_lon,
            body.bbox.min_lat,
            body.bbox.max_lon,
            body.bbox.max_lat,
        )
        try:
            osm_text = await run_in_threadpool(osm_fetch.fetch_bbox_osm, bbox)
        except osm_fetch.OverpassError as exc:
            # AreaTooLargeError is a subclass: one mapping covers both codes.
            return error_response(400, exc.code, str(exc))
        name, source = body.name, "bbox"

    elif media_type == "multipart/form-data":
        form = await request.form()
        raw_name = form.get("name")
        upload = form.get("osm_file")

        if not isinstance(raw_name, str) or not raw_name.strip():
            return _invalid(
                "a project name is required",
                ["form field 'name': must be a non-empty string"],
            )
        if upload is None or isinstance(upload, str):
            return _invalid(
                "an OSM XML file is required for this upload",
                [
                    "form field 'osm_file': attach an .osm or .osm.xml export "
                    "from openstreetmap.org"
                ],
            )

        osm_text = (await upload.read()).decode("utf-8", errors="replace")
        name, source = raw_name.strip(), "osm_file"

    else:
        return _invalid(
            "send JSON {name, bbox} or multipart form data {name, osm_file}",
            [f"content-type: {media_type or '(missing)'}"],
        )

    if not _looks_like_osm_xml(osm_text):
        return _invalid(
            "the uploaded data is not an OSM XML export",
            [
                "the file must be the raw .osm/.osm.xml XML download, not a PBF "
                "or an HTML page"
            ],
        )

    try:
        created = await run_in_threadpool(
            _build_project, name=name, source=source, osm_text=osm_text
        )
    except NoIntersectionError as exc:
        return _invalid(str(exc))
    except SumoError as exc:
        return error_response(
            500,
            CODE_SUMO_FAILED,
            "netconvert could not build a network from this OSM data",
            _sumo_details(exc),
        )

    return ProjectCreated.model_validate(created)


@router.post(
    "/projects/{project_id}/junction",
    response_model=ProjectSwitched,
    response_model_exclude_none=True,
    tags=["projects"],
)
async def select_junction(project_id: str, body: JunctionSelectBody):
    """Point the project at another junction of its already-built network.

    A switch to a different junction invalidates the stored demand (its
    approach/turn labels are the old junction's), so the demand files are
    deleted, the project goes back to ``network_ready`` and the response says
    why. Selecting the junction that is already the target is a no-op.
    """
    project = db.get_project(project_id, _db_path())
    if project is None:
        return _not_found(project_id)

    net_path = _net_path(project_id)
    if not net_path.exists():
        return _invalid(
            f"project {project_id!r} has no built network yet",
            ["create the network first (POST /projects)"],
        )

    candidates = await run_in_threadpool(_rank_from_net, net_path)
    valid_ids = [candidate["id"] for candidate in candidates]
    if body.junction_id not in valid_ids:
        return _invalid(
            f"junction {body.junction_id!r} is not an intersection of this network",
            ["valid junction ids: " + (", ".join(valid_ids) or "(none)")],
        )

    if body.junction_id == project.get("junction_id"):
        # Same target: the stored demand already belongs to it, so nothing is
        # rebuilt, cleared or annotated.
        return {"project": project}

    updated = db.update_project(
        project_id,
        _db_path(),
        junction_id=body.junction_id,
        status="network_ready",
    )
    if updated is None:  # cannot happen: the row was read moments ago
        return _not_found(project_id)
    _clear_demand(project_id)
    return {"project": updated, "note": NOTE_JUNCTION_CHANGED}


@router.get("/projects", response_model=ProjectList, tags=["projects"])
def list_projects():
    """Every project, oldest first."""
    return ProjectList.model_validate({"projects": db.list_projects(_db_path())})


@router.get("/projects/{project_id}", response_model=ProjectResponse, tags=["projects"])
def get_project(project_id: str):
    """One project by id; unknown ids are a 404 envelope."""
    project = db.get_project(project_id, _db_path())
    if project is None:
        return _not_found(project_id)
    return ProjectResponse.model_validate({"project": project})


@router.delete("/projects/{project_id}", status_code=204, tags=["projects"])
async def delete_project(project_id: str):
    """Delete one project for good: its folder, its jobs rows and its row.

    Order matters, and it is deliberate: the guard runs first, then the folder,
    then the database rows. If ``rmtree`` fails (a locked file on Windows, a
    permission problem) the exception propagates and the rows survive, so the
    caller never sees a 204 for a project that is still half on disk.

    A ``queued`` or ``running`` job blocks the delete with ``409 JOB_RUNNING``:
    the runner is writing into that same folder, so removing it mid-run would
    turn a failing job into a corrupted one. Let the job finish or fail, then
    delete (docs/api.md).

    The content-hash run cache (``<data_root>/cache.db``) is NOT touched. It is
    shared by every project and keyed by the hash of (network, demand, signal
    plan, seed), so its rows stay correct after a project is gone — they are
    merely unreachable — and dropping them would throw away results other
    projects' runs still reuse for free (AGENTS.md §11).
    """
    project = db.get_project(project_id, _db_path())
    if project is None:
        raise HTTPException(404, f"no project has the id {project_id!r}")

    active = [
        job
        for job in db.list_jobs(project_id, _db_path())
        if job["status"] in ACTIVE_JOB_STATUSES
    ]
    if active:
        job = active[0]
        return error_response(
            409,
            CODE_JOB_RUNNING,
            f"job {job['id']} is still {job['status']} for this project; "
            "wait for it to finish (or let it fail) before deleting",
            [f"active job: {job['id']} ({job['kind']}, {job['status']})"],
        )

    project_dir = _project_dir(project_id)
    if project_dir.exists():
        # Blocking filesystem work; kept off the event loop like the build does.
        await run_in_threadpool(shutil.rmtree, project_dir)

    db.delete_jobs_for_project(project_id, _db_path())
    if not db.delete_project(project_id, _db_path()):
        # The row vanished between the read above and this write (only another
        # delete can do that). Report it honestly instead of a 204.
        raise HTTPException(404, f"no project has the id {project_id!r}")

    return Response(status_code=204)
