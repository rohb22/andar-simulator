"""Inspect a SUMO network: approaches, compass labels and turn classification.

Everything downstream (demand CSV mapping, per-approach metrics, enforcer plans)
addresses a movement as ``(approach label, turn)``. Both labels are derived from
geometry only, never from edge names, so they work on any imported OSM network.

Conventions (AGENTS.md §7, docs/tasks/phase-1.md Task 1.5):

* SUMO `.net.xml` coordinates are projected metres with **x east, y north**.
* Bearing is ``degrees(atan2(dx, dy)) % 360``: north = 0, clockwise.
* A road edge is always directed from its ``from`` node to its ``to`` node. An
  *approach* ends at the junction, so its last shape segment points into the
  junction. An *exit* starts at the junction, so its first shape segment points
  away from it.
* The approach label is the side the traffic comes **from**, i.e. the compass
  side opposite to the inbound travel bearing. The north arm's traffic travels
  south (bearing ~180°) and is therefore labelled ``"N"``.

sumolib API actually used (sumolib 1.26.0, checked before writing this module):
``Net.getNode`` / ``Net.hasNode``, ``Node.getIncoming()``,
``Node.getConnections()``, ``Connection.getFrom()`` / ``getTo()``,
``Edge.getLaneNumber()`` and ``Edge.getShape()``.

``Net.getConnections(from_edge, to_edge)`` does **not** exist in this version and
``Edge.getConnections()`` requires a ``toEdge`` argument, so the junction's
connections are read from ``Node.getConnections()`` instead.
"""

import math
from collections import Counter
from dataclasses import dataclass, replace

import sumolib
from sumolib.net.edge import Edge

# Bearing windows in degrees for the side a road comes FROM (Task 1.5). These
# are fixed compass geometry, not tunable model parameters, so they stay here.
_SOURCE_NORTH = (157.5, 202.5)  # travel southbound -> road is on the north side
_SOURCE_WEST = (67.5, 112.5)  # travel eastbound -> road is on the west side
_SOURCE_EAST = (247.5, 292.5)  # travel westbound -> road is on the east side
_SOURCE_SOUTH_WRAP = 22.5  # south window wraps through north: (337.5, 360] U [0, 22.5]
_SOURCE_SOUTH_START = 337.5  # lower bound of the wrapped south window

# Turn classification thresholds in degrees (Task 1.5).
_STRAIGHT_MAX_DEG = 45.0  # smaller angle than this is straight through
_UTURN_MIN_DEG = 135.0  # larger angle than this is a U-turn, which we refuse

# Deterministic ordering for turn lists: left, through, right.
_TURN_ORDER = {"L": 0, "T": 1, "R": 2}
# Deterministic ordering for approaches in reports.
_LABEL_ORDER = {"N": 0, "E": 1, "S": 2, "W": 3}


class UTurnNotSupported(Exception):
    """A connection reverses direction; the project only models L/T/R movements."""


@dataclass(frozen=True)
class Approach:
    """An incoming edge at one junction: id, lane count and compass label."""

    edge_id: str
    lane_count: int
    label: str


@dataclass(frozen=True)
class TurnPair:
    """One (approach, turn, exit) movement with both compass labels."""

    from_edge_id: str
    turn: str
    to_edge_id: str
    from_label: str
    to_label: str


@dataclass(frozen=True)
class Movement:
    """One real movement, addressed by edge ids only (no compass label needed).

    This is the curation/phases view of a junction: a diagonal arm has real
    movements even though it has no compass label, and a human names it.
    """

    from_edge_id: str
    turn: str
    to_edge_id: str


def load_net(net_path) -> sumolib.net.Net:
    """Read a `.net.xml` with connections and traffic-light programs loaded."""
    return sumolib.net.readNet(str(net_path), withConnections=True, withPrograms=True)


def _bearing(dx: float, dy: float) -> float:
    """Compass bearing of a direction vector: north = 0, clockwise, in [0, 360)."""
    return math.degrees(math.atan2(dx, dy)) % 360.0


def _unit(dx: float, dy: float, edge_id: str) -> tuple[float, float]:
    """Normalise a direction vector, refusing zero-length geometry."""
    length = math.hypot(dx, dy)
    if length == 0.0:
        raise ValueError(f"edge {edge_id!r} has a zero-length shape segment")
    return dx / length, dy / length


def _first_segment(edge: Edge) -> tuple[float, float]:
    """Unit vector of the shape's first segment (away from the from-node)."""
    shape = edge.getShape()
    if len(shape) < 2:
        raise ValueError(f"edge {edge.getID()!r} has fewer than two shape points")
    return _unit(shape[1][0] - shape[0][0], shape[1][1] - shape[0][1], edge.getID())


def _last_segment(edge: Edge) -> tuple[float, float]:
    """Unit vector of the shape's last segment (into the to-node)."""
    shape = edge.getShape()
    if len(shape) < 2:
        raise ValueError(f"edge {edge.getID()!r} has fewer than two shape points")
    return _unit(
        shape[-1][0] - shape[-2][0], shape[-1][1] - shape[-2][1], edge.getID()
    )


def _source_label(bearing: float) -> str:
    """Map a travel bearing to the compass side the traffic comes from."""
    if _SOURCE_NORTH[0] < bearing <= _SOURCE_NORTH[1]:
        return "N"
    if _SOURCE_WEST[0] < bearing <= _SOURCE_WEST[1]:
        return "W"
    if _SOURCE_EAST[0] < bearing <= _SOURCE_EAST[1]:
        return "E"
    if bearing > _SOURCE_SOUTH_START or bearing <= _SOURCE_SOUTH_WRAP:
        return "S"
    raise ValueError(
        f"bearing {bearing:.1f} degrees is not within a cardinal compass window; "
        "only N/E/S/W arms are supported (a diagonal arm needs a human decision)"
    )


def approach_label(edge: Edge) -> str:
    """Return the compass label of the side an approach edge comes from."""
    dx, dy = _last_segment(edge)
    return _source_label(_bearing(dx, dy))


def approach_label_or_none(edge: Edge) -> str | None:
    """`approach_label`, but ``None`` for a diagonal (or unreadable) arm.

    The viewer must draw whatever geometry exists, so an arm outside the
    N/E/S/W windows is listed without a compass label instead of failing the
    whole response (addendum D.1). A diagonal arm still needs a human decision
    to become addressable demand: the curation names it (or falls back to
    ``edge:<id>``), and the non-curation internals then key it by its edge id
    (`junction_approaches_tolerant(..., fallback_to_edge_id=True)`).
    """
    try:
        return approach_label(edge)
    except ValueError:
        return None


def _exit_label(edge: Edge) -> str:
    """Return the compass label of the side an exit edge leads to.

    The exit's travel direction points away from the junction, so its compass
    side is the source side of the reversed direction: a northbound exit leads
    to the north arm and is labelled ``"N"``.
    """
    dx, dy = _first_segment(edge)
    return _source_label((_bearing(dx, dy) + 180.0) % 360.0)


def exit_label_or_none(edge: Edge) -> str | None:
    """`_exit_label`, but ``None`` when the exit leads to a diagonal arm."""
    try:
        return _exit_label(edge)
    except ValueError:
        return None


def _require_junction(net: sumolib.net.Net, junction_id: str):
    """Return the junction node, with a clear error when the id does not exist."""
    if not net.hasNode(junction_id):
        raise ValueError(f"junction {junction_id!r} is not in this network")
    return net.getNode(junction_id)


def junction_approaches(net: sumolib.net.Net, junction_id: str) -> list[Approach]:
    """List the real incoming edges of `junction_id` with compass labels.

    A junction whose two arms fall in the same compass window would otherwise
    produce duplicate labels; those get ``[edge_id]`` appended so callers can
    still tell them apart (the fixture does not hit this).
    """
    node = _require_junction(net, junction_id)
    approaches = [
        Approach(edge.getID(), edge.getLaneNumber(), approach_label(edge))
        for edge in node.getIncoming()
        if not edge.getID().startswith(":")
    ]
    approaches.sort(key=lambda a: (_LABEL_ORDER.get(a.label, len(_LABEL_ORDER)), a.edge_id))

    duplicates = Counter(a.label for a in approaches)
    return [
        replace(a, label=f"{a.label}[{a.edge_id}]")
        if duplicates[a.label] > 1
        else a
        for a in approaches
    ]


def junction_approaches_tolerant(
    net: sumolib.net.Net, junction_id: str, *, fallback_to_edge_id: bool = False
) -> tuple[list[Approach], list[str]]:
    """`junction_approaches` that tolerates diagonal arms and reports each one.

    Returns the approaches (same order and the same ``[edge_id]`` duplicate
    suffix as the strict version) plus one plain-language warning per diagonal
    arm, deduplicated.

    By default a diagonal arm is **skipped**: that is the viewer/network-endpoint
    variant, which draws the arm from its geometry without inventing a compass
    label (addendum D.1). With ``fallback_to_edge_id=True`` the arm is listed
    with its edge id as the label instead, so the non-curation internals (flows,
    metrics, permissions, turns) can attribute a demand row or a queue to it
    after a curation named it — they never raise on a diagonal arm.
    """
    node = _require_junction(net, junction_id)

    approaches: list[Approach] = []
    warnings: list[str] = []
    for edge in node.getIncoming():
        if edge.getID().startswith(":"):
            continue
        try:
            label = approach_label(edge)
        except ValueError as exc:
            warnings.append(str(exc))
            if not fallback_to_edge_id:
                continue
            label = edge.getID()
        approaches.append(Approach(edge.getID(), edge.getLaneNumber(), label))
    approaches.sort(key=lambda a: (_LABEL_ORDER.get(a.label, len(_LABEL_ORDER)), a.edge_id))

    duplicates = Counter(a.label for a in approaches)
    labelled = [
        replace(a, label=f"{a.label}[{a.edge_id}]")
        if duplicates[a.label] > 1
        else a
        for a in approaches
    ]
    return labelled, list(dict.fromkeys(warnings))


def classify_turn(net: sumolib.net.Net, from_edge: Edge, to_edge: Edge) -> str:
    """Classify a movement as ``"L"``, ``"T"`` or ``"R"``.

    Uses the signed angle between the inbound heading on `from_edge` and the
    outbound heading on `to_edge`. In x-east/y-north coordinates a positive
    cross product (``v_in x v_out > 0``) means the exit is to the driver's left.

    Raises `UTurnNotSupported` for reversals, which cannot occur after
    ``--no-turnarounds`` and would otherwise corrupt demand mapping.
    """
    vin_x, vin_y = _last_segment(from_edge)
    vout_x, vout_y = _first_segment(to_edge)

    dot = max(-1.0, min(1.0, vin_x * vout_x + vin_y * vout_y))
    angle = math.degrees(math.acos(dot))
    if angle > _UTURN_MIN_DEG:
        raise UTurnNotSupported(
            f"{from_edge.getID()!r} -> {to_edge.getID()!r} is a U-turn "
            f"({angle:.1f} degrees); only L/T/R movements are supported"
        )

    cross = vin_x * vout_y - vin_y * vout_x
    if angle < _STRAIGHT_MAX_DEG:
        return "T"
    return "L" if cross > 0 else "R"


def turn_pairs(net: sumolib.net.Net, junction_id: str) -> list[TurnPair]:
    """List every real (approach, turn, exit) movement at `junction_id`.

    One physical movement can have several lane-to-lane connections, so results
    are de-duplicated by ``(from_edge_id, to_edge_id)``. Internal ``:``-prefixed
    edges are skipped; they are junction geometry, not approaches or exits.
    U-turns are not filtered out: after ``--no-turnarounds`` their presence is a
    real network problem, and `classify_turn` raises for them.
    """
    node = _require_junction(net, junction_id)

    pairs: dict[tuple[str, str], TurnPair] = {}
    for connection in node.getConnections():
        from_edge = connection.getFrom()
        to_edge = connection.getTo()
        if from_edge.getID().startswith(":") or to_edge.getID().startswith(":"):
            continue
        key = (from_edge.getID(), to_edge.getID())
        if key in pairs:
            continue
        pairs[key] = TurnPair(
            from_edge_id=from_edge.getID(),
            turn=classify_turn(net, from_edge, to_edge),
            to_edge_id=to_edge.getID(),
            from_label=approach_label(from_edge),
            to_label=_exit_label(to_edge),
        )

    return sorted(
        pairs.values(),
        key=lambda p: (
            _LABEL_ORDER.get(p.from_label, len(_LABEL_ORDER)),
            p.from_label,
            _TURN_ORDER.get(p.turn, len(_TURN_ORDER)),
            p.to_edge_id,
        ),
    )


def junction_movements(
    net: sumolib.net.Net, junction_id: str
) -> list[Movement]:
    """Every real ``(from edge, turn, to edge)`` movement at `junction_id`.

    The label-free sibling of `turn_pairs`: it never asks for a compass label,
    so a diagonal arm still gets its movements (curation names the arm). U-turns
    are skipped and internal ``:``-prefixed edges are ignored. One physical
    movement with several lane-to-lane connections is de-duplicated.
    """
    node = _require_junction(net, junction_id)
    seen: set[tuple[str, str]] = set()
    movements: list[Movement] = []

    for connection in node.getConnections():
        from_edge = connection.getFrom()
        to_edge = connection.getTo()
        if from_edge.getID().startswith(":") or to_edge.getID().startswith(":"):
            continue
        key = (from_edge.getID(), to_edge.getID())
        if key in seen:
            continue
        try:
            turn = classify_turn(net, from_edge, to_edge)
        except UTurnNotSupported:
            continue
        seen.add(key)
        movements.append(Movement(key[0], turn, key[1]))

    movements.sort(
        key=lambda movement: (
            movement.from_edge_id,
            _TURN_ORDER.get(movement.turn, len(_TURN_ORDER)),
            movement.to_edge_id,
        )
    )
    return movements


def turns_by_approach(net: sumolib.net.Net, junction_id: str) -> dict[str, set[str]]:
    """The movements that actually exist at `junction_id`, keyed by approach name.

    This is the input the demand expander needs to stop assuming a through turn
    where the network has none (a T-junction's stem, addendum T.1). The key is
    the label `junction_approaches_tolerant` returns — including its
    ``[edge_id]`` suffix for duplicate labels — because that is what demand rows
    carry. A diagonal arm has no compass label, so it is keyed by its edge id
    (the same fallback the curation's ``edge:<id>`` token resolves to); it is
    never refused. Approaches are matched to their movements through the edge
    id, never the raw label, so duplicates stay distinct.
    """
    approaches, _warnings = junction_approaches_tolerant(
        net, junction_id, fallback_to_edge_id=True
    )
    label_by_edge = {
        approach.edge_id: (approach.label or approach.edge_id)
        for approach in approaches
    }
    available: dict[str, set[str]] = {}
    for movement in junction_movements(net, junction_id):
        label = label_by_edge.get(movement.from_edge_id)
        if label is not None:
            available.setdefault(label, set()).add(movement.turn)
    return available
