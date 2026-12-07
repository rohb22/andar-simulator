"""Demand endpoints: `POST`/`GET /projects/{id}/demand` (Task 3.6).

Implements the two `docs/api.md` sections with the Phase-2 modules, without
re-implementing any of their logic:

* `app.demand.csv_parse.parse_counts` — the strict two-schema parser (full and
  the two simple formats). Every rejection carries the whole `CsvError` list,
  never just the first one, so the upload page can show all of it at once.
* `app.demand.store.save_counts` — stores `demand/counts.csv` +
  `demand/counts.json`, and only when the file is valid (an earlier valid
  upload therefore survives a rejected one).
* `app.demand.expand.expand_counts` — fills the dimensions simple counts do not
  have (turn split, class mix / all-cars, approach split, unit), labeling every
  inference in `demand.assumptions` (AGENTS.md §7: never silent defaults). The
  turn split is restricted to the movements the curated intersection really
  has, so a T-junction's stem never gains a through turn (addendum T.1) and an
  excluded arm is never counted.
* `app.demand.flows.build_period_flows` — the label dry-run: before the upload
  is declared usable, every `complete` period is converted to flows in a
  scratch directory. This is validation only (no SUMO), and it turns a CSV
  whose approach labels do not match the curated arms into a 400 that lists the
  valid arms plus the mapping hint, instead of a broken run much later.

What one upload stores under `<project>/demand/`:

    counts.csv        the upload, byte-for-byte (store.py)
    counts.json       the parsed rows (store.py)
    upload_meta.json  {"approach_map", "turn_split", "assume_ph_mix",
                       "counts_unit"} — what the user chose, for GET and for
                       the later optimize step
    summary.json      the exact `DemandSummary` this endpoint returned

`summary.json` is the source of truth for `GET /projects/{id}/demand` and for
the period statuses the simulate/optimize precondition checks read. Nothing is
written — neither the counts nor `summary.json` — until the label dry-run has
passed, and only then does the project become `demand_ready`; a rejected upload
therefore leaves the previous demand exactly as it was. `approach_map` and the
curated arm resolution are applied to the in-memory rows before expansion; the
raw upload and its map are stored, so the stored counts keep the CSV's own
labels and a job repeats the same resolution.

Rejection shapes:

* CSV contents — `400` with `{"valid": false, "errors": [{code, row,
  message}, ...]}`, one entry per `CsvError` (the same body style as
  `POST /network/edits`, whose contract section documents a `valid`/`errors`
  payload for an invalid upload).
* Unusable labels after mapping / bad `turn_split` / bad `counts_unit` — `400
  VALIDATION` in the shared envelope, with the plain-language message (the arm
  resolution already lists the valid arm names and the mapping hint).
* A CSV approach that names no kept entering arm (an excluded edge, an old
  junction's label, a typo) — `400 VALIDATION` listing the valid arm names. The
  network viewer still renders every edge; the curation is where a human names
  or excludes one.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app import config as cfg
from app import db
from app.api.projects import _db_path, _net_path, _project_dir
from app.demand.csv_parse import CountsResult, parse_counts
from app.demand.expand import VALID_UNITS, expand_counts
from app.demand.flows import FlowBuildError, build_period_flows
from app.demand.store import (
    demand_dir,
    period_summary,
    save_counts,
)
from app.models.errors import CODE_NOT_FOUND, CODE_VALIDATION, error_response
from app.sim.curation import (
    Arm,
    Intersection,
    arms as curated_arms,
    intersection_path,
    load_or_default,
    movements as curated_movements,
)
from app.sim.network import load_net

router = APIRouter()

# Envelope code for a project that exists but cannot serve this request yet
# (docs/api.md, "Error envelope": 409 PRECONDITION).
CODE_PRECONDITION = "PRECONDITION"

# File names inside `<project>/demand/`.
UPLOAD_META = "upload_meta.json"
SUMMARY_JSON = "summary.json"

MESSAGE_NETWORK_MISSING = "network not built yet — create the project first"
MESSAGE_NO_DEMAND = "no demand uploaded yet"

# Form-field default and the accepted `counts_unit` values (from Task 2.3).
DEFAULT_COUNTS_UNIT = "vehicles"


# --- Schemas (docs/api.md "Core schemas") -----------------------------------


class CsvErrorOut(BaseModel):
    """One row error; the parser's 1-based physical line, header = 1."""

    code: str
    row: int
    message: str


class PeriodSummaryOut(BaseModel):
    """Coverage of one configured period by the uploaded counts."""

    id: str
    label: str
    window: str
    status: Literal["complete", "no_data"]
    total_vehicles: int
    covered_minutes: int
    assumed_zero: list[str]


class AssumptionOut(BaseModel):
    """One dimension inferred by the expansion step (Task 2.3)."""

    kind: Literal[
        "class_all_car",
        "class_mix",
        "turn_split",
        "approach_split",
        "counts_unit",
        "turn_split_adjusted",
    ]
    detail: str
    editable: bool
    values: dict | None = None


class DemandSummary(BaseModel):
    """The parsed, expanded and period-summarised demand of one upload."""

    valid: bool
    errors: list[CsvErrorOut]
    intersection_id: str | None
    format: Literal["full", "simple_approach", "simple_intersection"]
    classes_present: list[str]
    periods: list[PeriodSummaryOut]
    assumptions: list[AssumptionOut]
    notes: list[str]


class DemandResponse(BaseModel):
    """`200` body of `POST /projects/{id}/demand`."""

    demand: DemandSummary


class DemandStored(BaseModel):
    """`200` body of `GET /projects/{id}/demand`."""

    demand: DemandSummary
    approach_map: dict[str, str]


# --- Form-field parsing -----------------------------------------------------


class FormFieldError(Exception):
    """A multipart field the endpoint cannot interpret; rendered as 400."""

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


def _parse_json_object(name: str, raw: str | None) -> dict:
    """Read an optional JSON object form field (``{}`` when the field is absent)."""
    if raw is None or not raw.strip():
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise FormFieldError(
            f"form field {name!r} must be a JSON object, e.g. {{\"NE\": \"N\"}}; "
            f"got invalid JSON ({exc.msg} at column {exc.colno})"
        ) from exc
    if not isinstance(value, dict):
        raise FormFieldError(
            f"form field {name!r} must be a JSON object, e.g. {{\"NE\": \"N\"}}; "
            f"got {type(value).__name__}"
        )
    return value


def _parse_approach_map(raw: str | None) -> dict[str, str]:
    """The CSV-label -> network-label mapping; both sides must be non-empty text."""
    mapping = _parse_json_object("approach_map", raw)
    cleaned: dict[str, str] = {}
    for source, target in mapping.items():
        if not isinstance(source, str) or not source.strip():
            raise FormFieldError(
                "form field 'approach_map' must map non-empty CSV labels to "
                "non-empty network labels"
            )
        if not isinstance(target, str) or not target.strip():
            raise FormFieldError(
                f"form field 'approach_map' maps {source!r} to "
                f"{target!r}; the network label must be a non-empty string"
            )
        cleaned[source.strip()] = target.strip()
    return cleaned


def _parse_turn_split(raw: str | None) -> dict[str, float] | None:
    """Optional turn split, e.g. ``{"T": 0.7, "R": 0.15, "L": 0.15}``."""
    if raw is None or not raw.strip():
        return None
    split = _parse_json_object("turn_split", raw)
    owned: dict[str, float] = {}
    for turn, weight in split.items():
        # bool is an int subclass; `true` is not a weight.
        if isinstance(weight, bool) or not isinstance(weight, (int, float)):
            raise FormFieldError(
                f"form field 'turn_split' must give numeric weights; got "
                f"{weight!r} for turn {turn!r}"
            )
        owned[turn] = float(weight)
    return owned


def _parse_ph_mix(raw: str | None) -> bool | None:
    """Optional `assume_ph_mix`; ``None`` keeps the config default (off)."""
    if raw is None or not raw.strip():
        return None
    value = raw.strip().lower()
    if value in ("true", "1", "yes"):
        return True
    if value in ("false", "0", "no"):
        return False
    raise FormFieldError(
        f"form field 'assume_ph_mix' must be 'true' or 'false'; got {raw!r}"
    )


def _parse_counts_unit(raw: str | None) -> str:
    """Optional `counts_unit`; the default is vehicles per bin."""
    if raw is None or not raw.strip():
        return DEFAULT_COUNTS_UNIT
    unit = raw.strip().lower()
    if unit not in VALID_UNITS:
        raise FormFieldError(
            f"form field 'counts_unit' must be one of "
            f"{', '.join(VALID_UNITS)}; got {raw!r}"
        )
    return unit


# --- Error responses --------------------------------------------------------


def _csv_failure(counts: CountsResult) -> JSONResponse:
    """`400` with every CSV error, one `{code, row, message}` row each."""
    return JSONResponse(
        status_code=400,
        content={
            "valid": False,
            "errors": [
                {"code": error.code, "row": error.row, "message": error.message}
                for error in counts.errors
            ],
        },
    )


def _invalid(message: str, details: list[str] | None = None) -> JSONResponse:
    """`400 VALIDATION` in the shared envelope."""
    return error_response(400, CODE_VALIDATION, message, details)


# --- Upload pipeline --------------------------------------------------------


def _periods_of(counts: CountsResult) -> list[dict]:
    """The contract's `PeriodSummary` list, in configured order (Task 2.2)."""
    return [
        {
            "id": summary.period_id,
            "label": summary.label,
            "window": summary.window,
            "status": summary.status,
            "total_vehicles": summary.total_vehicles,
            "covered_minutes": summary.covered_minutes,
            "assumed_zero": summary.assumed_zero,
        }
        for summary in period_summary(counts)
    ]


# --- Curated approach resolution (Task C.2) ---------------------------------


def _approach_tokens(arm_list: list[Arm]) -> dict[str, str]:
    """The token each kept entering arm is addressed by, keyed by edge id.

    The canonical token is the arm name when it is unique, else its compass
    label when that is unambiguous, else ``edge:<id>``. Tokens are unique, so
    every row the expansion produces can be routed back to exactly one edge.
    """
    name_counts: dict[str, int] = {}
    for arm in arm_list:
        name = (arm.name or "").strip()
        if name:
            key = name.casefold()
            name_counts[key] = name_counts.get(key, 0) + 1
    label_counts: dict[str, int] = {}
    for arm in arm_list:
        if arm.from_label:
            label_counts[arm.from_label] = (
                label_counts.get(arm.from_label, 0) + 1
            )

    tokens: dict[str, str] = {}
    for arm in arm_list:
        name = (arm.name or "").strip()
        if name and name_counts[name.casefold()] == 1:
            tokens[arm.edge_id] = name
        elif arm.from_label and label_counts[arm.from_label] == 1:
            tokens[arm.edge_id] = arm.from_label
        else:
            tokens[arm.edge_id] = f"edge:{arm.edge_id}"

    # A name that collides with another arm's label/edge token would be
    # ambiguous; fall back to the always-unique edge key for the colliding arms.
    token_counts: dict[str, int] = {}
    for token in tokens.values():
        token_counts[token] = token_counts.get(token, 0) + 1
    for edge_id, token in list(tokens.items()):
        if token_counts[token] > 1:
            tokens[edge_id] = f"edge:{edge_id}"
    return tokens


def demand_arms(document: Intersection, net) -> tuple[list[Arm], dict[str, str]]:
    """The kept entering arms (natural order) and their canonical tokens."""
    arm_list = [
        arm for arm in curated_arms(document, net) if arm.role == "entering"
    ]
    return arm_list, _approach_tokens(arm_list)


def arm_choices(arm_list: list[Arm]) -> str:
    """The valid arm names, for an error message (``"X Street (N), E, edge:205"``)."""
    choices: list[str] = []
    for arm in arm_list:
        name = (arm.name or "").strip()
        if name and arm.from_label:
            choices.append(f"{name} ({arm.from_label})")
        elif name:
            choices.append(name)
        elif arm.from_label:
            choices.append(arm.from_label)
        else:
            choices.append(f"edge:{arm.edge_id}")
    return ", ".join(choices) or "(none)"


def _resolve_approach(
    raw: str, mapped: str, arm_list: list[Arm], tokens: dict[str, str]
) -> str:
    """Resolve one CSV approach value to its canonical token.

    Order (docs/api.md): arm name (case-insensitive, trimmed), compass label,
    then ``edge:<id>``. Never guesses: an ambiguous or unknown value raises with
    the valid arm names listed.
    """
    cleaned = (mapped or "").strip()

    named = [
        arm
        for arm in arm_list
        if (arm.name or "").strip()
        and (arm.name or "").strip().casefold() == cleaned.casefold()
    ]
    if len(named) == 1:
        return tokens[named[0].edge_id]
    if len(named) > 1:
        raise ValueError(
            f"approach {cleaned!r} names more than one arm "
            f"({', '.join(arm.edge_id for arm in named)}); use edge:<edge-id> "
            f"to pick one"
        )

    labelled = [arm for arm in arm_list if arm.from_label == cleaned]
    if len(labelled) == 1:
        return tokens[labelled[0].edge_id]
    if len(labelled) > 1:
        raise ValueError(
            f"approach label {cleaned!r} is shared by more than one arm "
            f"({', '.join(arm.edge_id for arm in labelled)}); use edge:<edge-id> "
            f"to pick one"
        )

    if cleaned.startswith("edge:"):
        edge_id = cleaned[len("edge:"):]
        if edge_id in tokens:
            return tokens[edge_id]

    raise ValueError(
        f"unknown approach {cleaned!r} after applying the approach mapping "
        f"(CSV label {raw!r}); valid arms are: {arm_choices(arm_list)}. Map the "
        "CSV's approach labels to these in the approach mapping step and retry"
    )


def resolve_counts_approaches(
    counts: CountsResult,
    document: Intersection,
    net,
    approach_map: dict[str, str] | None = None,
) -> list[str]:
    """Rewrite every row's approach to its curated token; return mapping notes.

    `approach_map` (the user's CSV-label -> network-label mapping) is applied
    first. ``simple_intersection`` rows have no approach and are left alone (the
    expansion splits them across the kept entering arms). Raises ``ValueError``
    with the valid arm names when a value names no kept entering arm — an
    excluded edge can therefore never enter flows.
    """
    arm_list, tokens = demand_arms(document, net)
    mapping = dict(approach_map or {})
    if not arm_list:
        raise ValueError(
            "the curated intersection keeps no entering arm — mark at least one "
            "arm as entering before uploading counts"
        )

    notes: list[str] = []
    seen: set[tuple[str, str]] = set()
    for row in counts.rows:
        if row.approach is None:
            continue
        raw = row.approach
        mapped = mapping.get(raw, raw)
        token = _resolve_approach(raw, mapped, arm_list, tokens)
        row.approach = token
        if (raw, token) not in seen and raw != token:
            seen.add((raw, token))
            notes.append(f"approach {raw!r} resolved to arm {token!r}")
    return notes


def curated_turns(
    document: Intersection, net, tokens: dict[str, str]
) -> dict[str, set[str]]:
    """The curated movements' turns per arm token (kept edges only)."""
    available: dict[str, set[str]] = {token: set() for token in tokens.values()}
    for movement in curated_movements(document, net):
        token = tokens.get(movement.from_edge_id)
        if token is not None:
            available[token].add(movement.turn)
    return available


def _dry_run_flows(
    net,
    junction_id: str,
    rows,
    periods: list[dict],
    *,
    approach_edges: dict[str, str],
    movements,
) -> None:
    """Build every `complete` period's flows in a scratch dir; SUMO is not run.

    This is the only check that proves the CSV's approach labels (after the
    user's mapping and the curated resolution) exist at the project's
    intersection. A scratch directory keeps the upload from writing any run
    output (AGENTS.md §11). The curated movements restrict exits, so an
    excluded edge never receives a flow.
    """
    period_by_id = {period[0]: period for period in cfg.PERIODS}
    complete = [period for period in periods if period["status"] == "complete"]
    with tempfile.TemporaryDirectory(prefix="andar-demand-") as scratch:
        for summary in complete:
            build_period_flows(
                net,
                junction_id,
                rows,
                period_by_id[summary["id"]],
                cfg.WARMUP_S,
                cfg.EVAL_S,
                Path(scratch) / f"{summary['id']}.rou.xml",
                approach_map={},
                movements=movements,
                approach_edges=approach_edges,
            )


def _write_json(path: Path, payload: dict) -> None:
    """Store one JSON artefact with UTF-8/LF, so it reads the same everywhere."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _process_upload(
    *,
    project: dict,
    csv_text: str,
    approach_map: dict[str, str],
    turn_split: dict[str, float] | None,
    assume_ph_mix: bool | None,
    counts_unit: str,
) -> tuple[dict | None, JSONResponse | None]:
    """Run the parse -> expand -> summarise -> dry-run -> store pipeline.

    Blocking (sumolib plus file IO), so the endpoint calls it in a worker
    thread. Returns `(demand_payload, None)` on success and `(None, response)`
    when the upload is rejected; nothing is declared demand-ready on rejection.
    """
    project_id = project["id"]
    project_dir = _project_dir(project_id)

    # 1. The strict parser decides first, and its whole error list goes back.
    # This pass is also what the summary and the expansion are built from;
    # save_counts() at the end merely persists the same text.
    counts = parse_counts(csv_text)
    if not counts.ok:
        return None, _csv_failure(counts)

    junction_id = project.get("junction_id")
    if not junction_id:
        return None, error_response(
            409,
            CODE_PRECONDITION,
            "no target junction selected yet — choose one with "
            "POST /projects/{id}/junction",
        )

    try:
        net = load_net(_net_path(project_id))
        # Task C.2: the intersection's curation decides which arms demand can
        # address and which movements exist. Excluded/internal edges never
        # enter the expansion or the flows.
        document = load_or_default(
            intersection_path(project_dir), net, center_junctions=junction_id
        )
        arm_list, tokens = demand_arms(document, net)
        resolution_notes = resolve_counts_approaches(
            counts, document, net, approach_map
        )
        available_turns = curated_turns(document, net, tokens)
        expanded = expand_counts(
            counts,
            [tokens[arm.edge_id] for arm in arm_list],
            turn_split=turn_split,
            assume_ph_mix=assume_ph_mix,
            counts_unit=counts_unit,
            available_turns=available_turns,
        )
        periods = _periods_of(counts)
        # 2. Label dry-run for every complete period (no SUMO, just validation).
        _dry_run_flows(
            net,
            junction_id,
            expanded.rows,
            periods,
            approach_edges={
                tokens[arm.edge_id]: arm.edge_id for arm in arm_list
            },
            movements=curated_movements(document, net),
        )
    except FlowBuildError as exc:
        return None, _invalid(exc.message)
    except ValueError as exc:
        # expand_counts / period-summary validation (bad split, no approaches,
        # unit not usable). The messages are already user-facing.
        return None, _invalid(str(exc))

    demand = {
        "valid": True,
        "errors": [],
        "intersection_id": counts.intersection_id,
        "format": counts.format,
        "classes_present": counts.classes_present,
        "periods": periods,
        "assumptions": [
            {
                "kind": assumption.kind,
                "detail": assumption.detail,
                "editable": assumption.editable,
                "values": assumption.values,
            }
            for assumption in expanded.assumptions
        ],
        "notes": list(counts.notes) + resolution_notes,
    }
    # Validate before persisting, so summary.json is always a contract body.
    summary = DemandSummary.model_validate(demand)

    # 3. Persist only a parse-valid AND network-usable upload, so a rejected
    # one leaves the previously stored demand exactly as it was.
    stored = save_counts(project_dir, csv_text)
    if not stored.ok:  # cannot happen: the same text was just parsed
        return None, _csv_failure(stored)

    # 4. Meta + summary first, then the status flip. Both files live beside the
    # counts they describe.
    target = demand_dir(project_dir)
    _write_json(
        target / UPLOAD_META,
        {
            "approach_map": approach_map,
            "turn_split": turn_split,
            "assume_ph_mix": assume_ph_mix,
            "counts_unit": counts_unit,
        },
    )
    _write_json(target / SUMMARY_JSON, summary.model_dump(mode="json"))

    updated = db.update_project(project_id, _db_path(), status="demand_ready")
    if updated is None:  # cannot happen: the row was read moments ago
        raise RuntimeError(f"project {project_id!r} disappeared during upload")

    return summary.model_dump(mode="json"), None


# --- Endpoints --------------------------------------------------------------


@router.post(
    "/projects/{project_id}/demand",
    response_model=DemandResponse,
    tags=["demand"],
)
async def upload_demand(
    project_id: str,
    csv_file: UploadFile = File(...),
    approach_map: str | None = Form(None),
    turn_split: str | None = Form(None),
    assume_ph_mix: str | None = Form(None),
    counts_unit: str | None = Form(None),
):
    """Upload counts (full or simple schema) and store the labelled demand."""
    project = db.get_project(project_id, _db_path())
    if project is None:
        raise HTTPException(
            status_code=404, detail=f"no project has the id {project_id!r}"
        )

    if not _net_path(project_id).is_file():
        return error_response(409, CODE_PRECONDITION, MESSAGE_NETWORK_MISSING)

    try:
        parsed_map = _parse_approach_map(approach_map)
        parsed_split = _parse_turn_split(turn_split)
        parsed_mix = _parse_ph_mix(assume_ph_mix)
        parsed_unit = _parse_counts_unit(counts_unit)
    except FormFieldError as exc:
        return _invalid("invalid demand upload field", [exc.detail])

    try:
        csv_text = (await csv_file.read()).decode("utf-8")
    except UnicodeDecodeError:
        return _invalid(
            "the counts CSV is not UTF-8 text",
            ["save or export the CSV as UTF-8 and upload it again"],
        )

    demand, error = await run_in_threadpool(
        _process_upload,
        project=project,
        csv_text=csv_text,
        approach_map=parsed_map,
        turn_split=parsed_split,
        assume_ph_mix=parsed_mix,
        counts_unit=parsed_unit,
    )
    if error is not None:
        return error
    return DemandResponse.model_validate({"demand": demand})


@router.get(
    "/projects/{project_id}/demand",
    response_model=DemandStored,
    tags=["demand"],
)
def get_demand(project_id: str):
    """The stored summary plus the approach mapping the upload used."""
    project = db.get_project(project_id, _db_path())
    if project is None:
        raise HTTPException(
            status_code=404, detail=f"no project has the id {project_id!r}"
        )

    target = demand_dir(_project_dir(project_id))
    summary_path = target / SUMMARY_JSON
    if not summary_path.is_file():
        return error_response(404, CODE_NOT_FOUND, MESSAGE_NO_DEMAND)

    meta_path = target / UPLOAD_META
    meta = (
        json.loads(meta_path.read_text(encoding="utf-8"))
        if meta_path.is_file()
        else {}
    )
    return DemandStored.model_validate(
        {
            "demand": json.loads(summary_path.read_text(encoding="utf-8")),
            "approach_map": meta.get("approach_map", {}),
        }
    )
