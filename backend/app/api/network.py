"""Display geometry for one project's SUMO network (Task 3.4).

Implements `GET /projects/{id}/network` from `docs/api.md` exactly: every
junction and edge of the built `.net.xml` in map coordinates, the target
junction's compass labels, its L/T/R movements and the network version.

Three conventions are worth knowing:

* **Labels.** ``label`` is set only on edges that touch the selected junction:
  approach edges get their Phase-1 compass label (`junction_approaches`), exit
  edges the label of the movement that leads onto them (`turn_pairs.to_label`).
  Every other edge carries no label at all — a compass letter only means
  something relative to one junction, and the response is serialised with
  ``response_model_exclude_none`` so the key is absent rather than ``null``.
* **Warnings.** A diagonal arm (bearing outside the N/E/S/W ±45° windows) is
  rendered but left unlabelled, and the reason goes into `warnings`; the same
  geometry would otherwise be a 500. Movements through such an arm are omitted
  from `turns` rather than guessed at (addendum D.1). Once the project has a
  stored curation (`net/intersection.json`), the bearing/U-turn notes it
  already answers are dropped: naming or excluding an arm is the human decision
  that made them actionable, so repeating them would read as an error.
* **One-way.** A real road edge is two-way when its reverse twin exists, i.e.
  when another real edge runs from its ``to`` node back to its ``from`` node;
  otherwise it is one-way. This is the honest test on the built network: OSM
  ``oneway`` tags are already baked into the edge set by netconvert.
* **Coordinates.** The `.net.xml` stores projected metres. ``net.
  convertXY2LonLat`` is the documented way back to lon/lat, but sumolib
  implements it with **pyproj**, which is not in ``backend/requirements.txt``
  (AGENTS §2: no new dependency without a reason). So this module uses the
  sumolib converter when pyproj happens to be available and otherwise inverts
  the projection itself from the net's own ``<location>`` metadata. Both paths
  are the same math SUMO used to project the data; on the committed fixture the
  built-in inverse reproduces the original OSM coordinates to ~1 cm.

Dead ends are included on purpose: the map view must show the full network it
came from, not just the arms of the target junction.
"""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app import db
from app.api.projects import _db_path, _net_path, _project_dir
from app.sim.curation import intersection_path
from app.sim.network import (
    UTurnNotSupported,
    approach_label_or_none,
    classify_turn,
    exit_label_or_none,
    junction_approaches_tolerant,
    load_net,
    turn_pairs,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# SUMO vClasses reported per lane, in fixed order so the payload is stable.
# These are the classes AGENTS.md §6 can put on a lane (tricycle/ebike map to
# `moped`), not every class SUMO knows.
REPORTED_VCLASSES = ("passenger", "bus", "truck", "motorcycle", "moped")

# Geo/version state written and bumped by the network-edit endpoints (Task
# 3.5). This endpoint only reads it, so a version survives a backend restart.
NETWORK_STATE_REL = Path("net") / "network_state.json"
# Version reported while that file does not exist yet (a freshly built network).
INITIAL_NETWORK_VERSION = 1

# Decimal places for lon/lat: 1e-6 degrees is ~0.1 m, well below map precision,
# and keeps the shape arrays small.
LONLAT_DECIMALS = 6

# WGS84 and the UTM scale factor: fixed projection facts, not model parameters,
# so they live next to the inverse projection that uses them (the precedent is
# `app.sim.network`, which keeps its bearing windows in place).
_WGS84_A = 6378137.0
_WGS84_F = 1.0 / 298.257223563
_UTM_SCALE = 0.9996
_UTM_FALSE_EASTING = 500000.0
_UTM_FALSE_NORTHING_SOUTH = 10000000.0
_WGS84_E2 = _WGS84_F * (2.0 - _WGS84_F)
_WGS84_EP2 = _WGS84_E2 / (1.0 - _WGS84_E2)
_WGS84_E1 = (1.0 - math.sqrt(1.0 - _WGS84_E2)) / (1.0 + math.sqrt(1.0 - _WGS84_E2))

LonLat = tuple[float, float]
LonLatConverter = Callable[[float, float], LonLat]


# --- Schemas (docs/api.md "GET /projects/{id}/network") ---------------------


class Junction(BaseModel):
    """One junction, in map coordinates."""

    id: str
    type: str
    lon: float
    lat: float


class Lane(BaseModel):
    """One lane: its index, speed and the vClasses allowed on it."""

    index: int
    speed_kmh: float
    allows: list[str]


class Edge(BaseModel):
    """One road edge between two junctions, with its display shape."""

    id: str
    from_junction: str
    to_junction: str
    name: str
    lane_count: int
    speed_kmh: float
    one_way: bool
    # None = the edge does not touch the selected junction; the key is then
    # omitted from the response (docs/api.md).
    label: str | None = None
    shape: list[list[float]]
    lanes: list[Lane]


class Turn(BaseModel):
    """One (approach, turn, exit) movement at the selected junction."""

    from_edge: str
    to_edge: str
    turn: str
    from_label: str
    to_label: str


class NetworkResponse(BaseModel):
    """The whole `GET /projects/{id}/network` body."""

    junctions: list[Junction]
    edges: list[Edge]
    turns: list[Turn]
    junction_id: str
    network_version: int
    # Plain-language notes the viewer shows, e.g. a diagonal (unlabelled) arm.
    warnings: list[str] = Field(default_factory=list)


# --- Projection -------------------------------------------------------------


class _UtmProjection:
    """Inverse UTM, built from a network's own ``projParameter``.

    Uses Snyder's inverse Transverse Mercator series ("Map Projections — A
    Working Manual", USGS Professional Paper 1395, 1987, §8-4). It is the
    fallback for ``net.convertXY2LonLat``, which needs pyproj.

    ``x_offset``/``y_offset`` are the net's ``netOffset``: network coordinates
    plus the offset are the raw projected metres (the same adjustment sumolib
    does before calling pyproj).
    """

    def __init__(self, zone: int, south: bool, x_offset: float, y_offset: float):
        self._zone = zone
        self._south = south
        self._x_offset = x_offset
        self._y_offset = y_offset
        self._central_meridian = math.radians((zone - 1) * 6 - 180 + 3)

    def __call__(self, x: float, y: float) -> LonLat:
        easting = x - self._x_offset - _UTM_FALSE_EASTING
        northing = y - self._y_offset
        if self._south:
            northing -= _UTM_FALSE_NORTHING_SOUTH

        # Footprint latitude (the latitude whose meridian arc equals `northing`).
        arc = northing / _UTM_SCALE
        mu = arc / (
            _WGS84_A * (1.0 - _WGS84_E2 / 4.0 - 3.0 * _WGS84_E2**2 / 64.0
                        - 5.0 * _WGS84_E2**3 / 256.0)
        )
        phi1 = (
            mu
            + (3.0 * _WGS84_E1 / 2.0 - 27.0 * _WGS84_E1**3 / 32.0)
            * math.sin(2.0 * mu)
            + (21.0 * _WGS84_E1**2 / 16.0 - 55.0 * _WGS84_E1**4 / 32.0)
            * math.sin(4.0 * mu)
            + (151.0 * _WGS84_E1**3 / 96.0) * math.sin(6.0 * mu)
            + (1097.0 * _WGS84_E1**4 / 512.0) * math.sin(8.0 * mu)
        )

        sin_phi1 = math.sin(phi1)
        cos_phi1 = math.cos(phi1)
        tan_phi1 = math.tan(phi1)
        c1 = _WGS84_EP2 * cos_phi1**2
        t1 = tan_phi1**2
        n1 = _WGS84_A / math.sqrt(1.0 - _WGS84_E2 * sin_phi1**2)
        r1 = (
            _WGS84_A * (1.0 - _WGS84_E2)
            / (1.0 - _WGS84_E2 * sin_phi1**2) ** 1.5
        )
        d = easting / (n1 * _UTM_SCALE)

        lat = phi1 - (n1 * tan_phi1 / r1) * (
            d**2 / 2.0
            - (5.0 + 3.0 * t1 + 10.0 * c1 - 4.0 * c1**2 - 9.0 * _WGS84_EP2)
            * d**4 / 24.0
            + (61.0 + 90.0 * t1 + 298.0 * c1 + 45.0 * t1**2 - 252.0 * _WGS84_EP2
               - 3.0 * c1**2) * d**6 / 720.0
        )
        lon = self._central_meridian + (
            d
            - (1.0 + 2.0 * t1 + c1) * d**3 / 6.0
            + (5.0 - 2.0 * c1 + 28.0 * t1 - 3.0 * c1**2 + 8.0 * _WGS84_EP2
               + 24.0 * t1**2) * d**5 / 120.0
        ) / cos_phi1
        return math.degrees(lon), math.degrees(lat)


def _proj_parameters(net) -> str:
    """The net's ``projParameter`` string (sumolib exposes it on `_location`)."""
    location = getattr(net, "_location", None) or {}
    return str(location.get("projParameter") or "")


def _utm_projection(net) -> _UtmProjection | None:
    """Build the inverse projection when the net uses plain WGS84 UTM, else None.

    Anything else (a different projection, another ellipsoid, ``!`` = no geo
    reference) returns None so the caller fails loudly instead of inventing
    coordinates.
    """
    parameters = _proj_parameters(net).split()
    tokens = {
        token[1:].split("=", 1)[0]: token[1:].split("=", 1)[1]
        for token in parameters
        if token.startswith("+") and "=" in token
    }
    if tokens.get("proj") != "utm":
        return None
    if not {"WGS84"} & {tokens.get("ellps"), tokens.get("datum")}:
        return None
    try:
        zone = int(tokens["zone"])
    except (KeyError, ValueError):
        return None
    if not 1 <= zone <= 60:
        return None

    x_offset, y_offset = net.getLocationOffset()
    return _UtmProjection(zone, "+south" in parameters, x_offset, y_offset)


def _lonlat_converter(net) -> LonLatConverter:
    """Return ``f(x, y) -> (lon, lat)`` for the net's projected coordinates."""
    if not net.hasGeoProj():
        raise RuntimeError(
            "this network has no geographic reference (projParameter '!'), so it "
            "cannot be drawn on a map"
        )

    # Preferred: sumolib's own converter, which is exact by construction. It
    # raises ImportError when pyproj is missing (probed once, not per point).
    try:
        net.convertXY2LonLat(0.0, 0.0)
    except ImportError:
        projection = _utm_projection(net)
        if projection is None:
            raise RuntimeError(
                "pyproj is not installed and this backend cannot invert the "
                f"network projection {_proj_parameters(net)!r} by itself"
            ) from None
        return projection

    return net.convertXY2LonLat


def _lonlat_point(lonlat: LonLatConverter, point) -> list[float]:
    """One shape point as ``[lon, lat]``, rounded to display precision."""
    lon, lat = lonlat(point[0], point[1])
    return [round(lon, LONLAT_DECIMALS), round(lat, LONLAT_DECIMALS)]


# --- Network -> payload -----------------------------------------------------


def _real_edges(net) -> list:
    """Every road edge of the net (internal ``:`` geometry edges are not roads)."""
    return [edge for edge in net.getEdges() if not edge.getID().startswith(":")]


def _junction_payload(node, lonlat: LonLatConverter) -> Junction:
    lon, lat = lonlat(*node.getCoord())
    return Junction(
        id=node.getID(),
        type=str(node.getType()),
        lon=round(lon, LONLAT_DECIMALS),
        lat=round(lat, LONLAT_DECIMALS),
    )


def _lane_payload(lane) -> Lane:
    return Lane(
        index=lane.getIndex(),
        speed_kmh=lane.getSpeed() * 3.6,
        allows=[vclass for vclass in REPORTED_VCLASSES if lane.allows(vclass)],
    )


def _turn_payloads(net, junction_id: str) -> tuple[list[Turn], list[str]]:
    """The junction's movements, plus warnings for anything that had to be skipped.

    `turn_pairs` is the strict Phase-1 listing and raises on the first arm it
    cannot label (or U-turn it meets), which would turn a render request into a
    500. When that happens, every connection whose two ends still resolve is
    listed instead and each skipped U-turn becomes a warning. A clean network
    always takes the strict path, so its `turns` stay byte-identical.
    """
    try:
        pairs = turn_pairs(net, junction_id)
    except (ValueError, UTurnNotSupported):
        return _turns_from_connections(net, junction_id)

    return [
        Turn(
            from_edge=pair.from_edge_id,
            to_edge=pair.to_edge_id,
            turn=pair.turn,
            from_label=pair.from_label,
            to_label=pair.to_label,
        )
        for pair in pairs
    ], []


def _turns_from_connections(net, junction_id: str) -> tuple[list[Turn], list[str]]:
    """De-duplicated movements whose approach and exit both carry a label.

    Mirrors `turn_pairs` (same `(from, to)` de-duplication and internal-edge
    skip), but skips an unlabelled end instead of raising and reports skipped
    U-turns. Deterministically sorted by (from_label, turn, to_edge).
    """
    node = net.getNode(junction_id)
    turns: list[Turn] = []
    warnings: list[str] = []
    seen: set[tuple[str, str]] = set()

    for connection in node.getConnections():
        from_edge = connection.getFrom()
        to_edge = connection.getTo()
        if from_edge.getID().startswith(":") or to_edge.getID().startswith(":"):
            continue
        key = (from_edge.getID(), to_edge.getID())
        if key in seen:
            continue
        seen.add(key)

        from_label = approach_label_or_none(from_edge)
        to_label = exit_label_or_none(to_edge)
        if from_label is None or to_label is None:
            continue
        try:
            turn = classify_turn(net, from_edge, to_edge)
        except UTurnNotSupported as exc:
            warnings.append(str(exc))
            continue
        turns.append(
            Turn(
                from_edge=key[0],
                to_edge=key[1],
                turn=turn,
                from_label=from_label,
                to_label=to_label,
            )
        )

    turns.sort(key=lambda turn: (turn.from_label, turn.turn, turn.to_edge))
    return turns, list(dict.fromkeys(warnings))


def _labels_and_turns(
    net, junction_id: str
) -> tuple[dict[str, str], list[Turn], list[str]]:
    """Compass labels of the edges that touch `junction_id`, plus its movements.

    Approaches come from the tolerant Phase-1 listing; exits are labelled by
    the movements that reach them. Both are geometry-derived, so no edge name
    is trusted. Diagonal arms are listed in `warnings` and stay unlabelled.
    """
    approaches, warnings = junction_approaches_tolerant(net, junction_id)
    turns, turn_warnings = _turn_payloads(net, junction_id)

    labels = {approach.edge_id: approach.label for approach in approaches}
    for turn in turns:
        labels.setdefault(turn.to_edge, turn.to_label)
    return labels, turns, list(dict.fromkeys(warnings + turn_warnings))


# Raw geometry notes a stored curation already answers: naming or excluding a
# diagonal arm, or accepting a U-turn, is the human decision they ask for.
CURATION_RESOLVED_MARKERS = ("compass window", "U-turn")


def _warnings_after_curation(warnings: list[str], curated: bool) -> list[str]:
    """Drop the notes a stored curation has already resolved; keep the rest."""
    if not curated:
        return warnings
    return [
        warning
        for warning in warnings
        if not any(marker in warning for marker in CURATION_RESOLVED_MARKERS)
    ]


def _edge_payload(edge, labels: dict[str, str], pairs: set[tuple[str, str]],
                  lonlat: LonLatConverter) -> Edge:
    from_id = edge.getFromNode().getID()
    to_id = edge.getToNode().getID()
    return Edge(
        id=edge.getID(),
        from_junction=from_id,
        to_junction=to_id,
        name=edge.getName() or "",
        lane_count=edge.getLaneNumber(),
        speed_kmh=edge.getSpeed() * 3.6,
        # Two-way iff a real edge runs the other way between the same nodes.
        one_way=(to_id, from_id) not in pairs,
        label=labels.get(edge.getID()),
        shape=[_lonlat_point(lonlat, point) for point in edge.getShape()],
        lanes=[_lane_payload(lane) for lane in edge.getLanes()],
    )


def build_network(
    net, junction_id: str, network_version: int, curated: bool = False
) -> NetworkResponse:
    """Build the whole response for an already-read net (also used by tests).

    ``curated`` says the project has a stored intersection document; the raw
    diagonal/U-turn notes such a curation already answers are then dropped.
    """
    lonlat = _lonlat_converter(net)
    edges = _real_edges(net)
    pairs = {(edge.getFromNode().getID(), edge.getToNode().getID()) for edge in edges}
    labels, turns, warnings = _labels_and_turns(net, junction_id)
    warnings = _warnings_after_curation(warnings, curated)

    return NetworkResponse(
        junctions=[
            _junction_payload(node, lonlat)
            for node in net.getNodes()
            if not node.getID().startswith(":")
        ],
        edges=[
            _edge_payload(edge, labels, pairs, lonlat) for edge in edges
        ],
        turns=turns,
        junction_id=junction_id,
        network_version=network_version,
        warnings=warnings,
    )


# --- Network version --------------------------------------------------------


def network_version(project_id: str) -> int:
    """The project's network version; 1 until the edit endpoints (Task 3.5) bump it.

    Kept in `net/network_state.json` so the counter survives a restart. A
    corrupt file is reported in the log rather than silently trusted or guessed
    at.
    """
    state_path = _project_dir(project_id) / NETWORK_STATE_REL
    if not state_path.exists():
        return INITIAL_NETWORK_VERSION

    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning(
            "cannot read %s (%s); reporting network_version %d",
            state_path,
            exc,
            INITIAL_NETWORK_VERSION,
        )
        return INITIAL_NETWORK_VERSION

    version = state.get("network_version") if isinstance(state, dict) else None
    if isinstance(version, int) and not isinstance(version, bool) and version >= 1:
        return version

    logger.warning(
        "%s has no usable 'network_version'; reporting %d",
        state_path,
        INITIAL_NETWORK_VERSION,
    )
    return INITIAL_NETWORK_VERSION


# --- Endpoint ---------------------------------------------------------------


def _read_network(net_path: Path, junction_id: str, project_id: str) -> NetworkResponse:
    """Blocking work: read the net file and build the payload."""
    curated = intersection_path(_project_dir(project_id)).is_file()
    return build_network(
        load_net(net_path), junction_id, network_version(project_id), curated=curated
    )


@router.get(
    "/projects/{project_id}/network",
    response_model=NetworkResponse,
    response_model_exclude_none=True,
    tags=["network"],
)
async def get_network(project_id: str):
    """Geometry of one project's network (docs/api.md).

    The contract lists only `404` for this endpoint, so a project whose network
    is not built yet is also a 404 — with a message saying what is missing.
    """
    project = db.get_project(project_id, _db_path())
    if project is None:
        # Plain raise: `app.main` renders HTTPException(404) as the NOT_FOUND
        # envelope.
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

    return await run_in_threadpool(_read_network, net_path, junction_id, project_id)
