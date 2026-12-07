"""Single-approach phase plans for one intersection (addendum, Task P.1).

A phase plan is an ordered list of phases. Every phase serves exactly **one
approach** (one ``from_edge``) and lists that approach's real turns. One
approach green at a time means there is no opposing green movement, so the
approach's turns (including lefts) cannot conflict — the plan is safe by
construction and the operator instruction stays one sentence ("Hold
Northbound"). Movement groups are deliberately not merged; see
``docs/assumptions.md`` C1.

The stored file is ``<project>/net/phases.json``::

    {"phases": [{"id": "p1", "name": "Northbound",
                 "movements": [["201", "-202"], ...]}, ...]}

Defaults are built from the junction itself, never from label-keyed helpers:
every incoming edge that has at least one real L/T/R movement (U-turns skipped)
becomes a phase, so diagonal/unlabelled arms get a phase too. A phase is named
after its approach label only when that label is unambiguous ("Northbound"),
otherwise ``"Arm <edge-id>"`` (the human renames it in the editor). Phases are
ordered N, E, S, W, then the remaining arms by edge id.

Approach keys: wherever an API names an approach, it may use a compass label
(``"N"``) or an explicit ``edge:<edge-id>`` key (unlabelled/diagonal arms must
use the latter); `approach_key` validates a key against the junction's incoming
edges and lists the valid keys on failure. Demand/jobs are not wired to this
helper yet (addendum, Task P.1).

Validation rejects (plain messages, 400 VALIDATION at the API) an empty plan,
an empty phase, unknown movements (listing the valid ones), a movement used
twice, and — the core rule — a phase whose movements come from more than one
from-edge. Real movements that no phase lists are reported as ``unassigned``
and are never green.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app.sim.curation import (
    Arm,
    Intersection,
    arms as curated_arms,
    default_intersection,
    movements as curated_movements,
)
from app.sim.network import approach_label_or_none, junction_movements

# The plan lives next to the built network (docs/api.md).
PHASES_REL = Path("net") / "phases.json"

# Explicit edge keys, e.g. ``edge:201`` (an arm with no compass label).
EDGE_KEY_PREFIX = "edge:"

# Deterministic ordering: compass sides first (N, E, S, W), arms without a
# label last; within a phase, turns by L, T, R. Compass geometry and turn order,
# not tuning parameters, so they live with the rules that use them.
LABEL_ORDER = {"N": 0, "E": 1, "S": 2, "W": 3}
TURN_ORDER = {"L": 0, "T": 1, "R": 2}

# Operator-facing names for an unambiguous compass label.
COMPASS_NAMES = {
    "N": "Northbound",
    "E": "Eastbound",
    "S": "Southbound",
    "W": "Westbound",
}

Movement = tuple[str, str]


class PhaseValidationError(ValueError):
    """A phase plan the API must reject with ``400 VALIDATION``.

    ``details`` carries the supplementary lines of the contract envelope (for
    example the list of valid movements when an id is unknown).
    """

    def __init__(self, message: str, details: list[str] | None = None):
        super().__init__(message)
        self.details = list(details or [])


class ApproachKeyError(ValueError):
    """A compass label / ``edge:<id>`` key that names no approach of a junction."""


@dataclass(frozen=True)
class Phase:
    """One green phase: a name and the real movements of one approach."""

    id: str
    name: str
    movements: tuple[Movement, ...]

    @property
    def from_edge(self) -> str | None:
        """The single approach edge this phase serves (``None`` when empty)."""
        return self.movements[0][0] if self.movements else None

    def to_dict(self) -> dict:
        """JSON-safe shape stored in ``phases.json`` (docs/api.md)."""
        return {
            "id": self.id,
            "name": self.name,
            "movements": [list(movement) for movement in self.movements],
        }


@dataclass(frozen=True)
class PhasePlan:
    """A phase list plus the leftovers and notes the API reports."""

    phases: tuple[Phase, ...]
    unassigned: tuple[Movement, ...] = ()
    warnings: tuple[str, ...] = ()
    source: Literal["stored", "default"] = "default"


# --- Junction inspection (no label-keyed helpers) ---------------------------


def _node(net, junction_id: str):
    """The junction node, with a plain error for an unknown id."""
    if not net.hasNode(junction_id):
        raise ValueError(f"junction {junction_id!r} is not in this network")
    return net.getNode(junction_id)


def _incoming_edges(node) -> list:
    """Real incoming edges (``:``-prefixed edges are junction geometry)."""
    return [edge for edge in node.getIncoming() if not edge.getID().startswith(":")]


def _approach_order_key(label: str | None, edge_id: str) -> tuple[int, str]:
    rank = LABEL_ORDER[label] if label in LABEL_ORDER else len(LABEL_ORDER)
    return (rank, edge_id)


def _ordered_approaches(node) -> list[tuple[str, str | None]]:
    """``(edge_id, compass_label_or_None)`` ordered N, E, S, W, then edge id."""
    approaches = [
        (edge.getID(), approach_label_or_none(edge)) for edge in _incoming_edges(node)
    ]
    approaches.sort(key=lambda item: _approach_order_key(item[1], item[0]))
    return approaches


def _movements_by_edge(net, junction_id: str) -> dict[str, list[Movement]]:
    """The real L/T/R movements of each approach edge, in canonical order.

    Read straight from the junction's connections (`network.junction_movements`),
    not from a label-keyed helper, so an arm without a compass label still gets
    its movements. Duplicate lane-to-lane connections collapse to one
    ``(from, to)`` pair; internal edges and U-turns are skipped.
    """
    collected: dict[str, list[Movement]] = {}
    for movement in junction_movements(net, junction_id):
        collected.setdefault(movement.from_edge_id, []).append(
            (movement.from_edge_id, movement.to_edge_id)
        )
    return collected


def _ordered_movements(
    approaches: list[tuple[str, str | None]],
    by_edge: dict[str, list[Movement]],
) -> list[Movement]:
    """Every real movement in canonical (phase, then turn) order."""
    return [
        movement
        for edge_id, _label in approaches
        for movement in by_edge.get(edge_id, ())
    ]


def _format_movement(movement: Movement) -> str:
    return f"{movement[0]} -> {movement[1]}"


def _format_valid_movements(movements: list[Movement]) -> str:
    return ", ".join(_format_movement(movement) for movement in movements) or "(none)"


# --- Defaults ---------------------------------------------------------------


def _arm_order_key(arm: Arm) -> tuple[int, str]:
    """Natural arm order: N, E, S, W, then diagonal/unlabelled, then edge id."""
    return (
        LABEL_ORDER.get(arm.from_label, len(LABEL_ORDER))
        if arm.from_label is not None
        else len(LABEL_ORDER),
        arm.edge_id,
    )


def _naming_warning(arm: Arm) -> str:
    """The plain note shown when an arm's phase needs the edge-id fallback."""
    if arm.from_label is None:
        return (
            f"approach {arm.edge_id} has no compass label (diagonal or "
            f"unreadable arm) — its phase is named 'Arm {arm.edge_id}'"
        )
    return (
        f"approach {arm.edge_id} shares compass label {arm.from_label} with "
        f"another approach — its phase is named 'Arm {arm.edge_id}'"
    )


def phases_from_curation(
    document: Intersection, net
) -> tuple[list[Phase], list[str]]:
    """One phase per kept entering arm: curated names, curated order.

    A phase name is the curation name when the human set one, else the compass
    label when it is unambiguous (``"Northbound"``), else ``"Arm <edge-id>"``
    with a naming warning. Arms with no real movement toward a kept exit get no
    phase (a green light would have nothing to serve); ``plan_from_phases``
    reports that. ``phase_order`` decides the leading arms; unlisted arms keep
    their natural N/E/S/W-then-edge-id order after them.
    """
    entering = [arm for arm in curated_arms(document, net) if arm.role == "entering"]
    by_edge = {arm.edge_id: arm for arm in entering}

    movements_by_edge: dict[str, list[Movement]] = {}
    for movement in curated_movements(document, net):
        movements_by_edge.setdefault(movement.from_edge_id, []).append(
            (movement.from_edge_id, movement.to_edge_id)
        )

    label_counts = Counter(arm.from_label for arm in entering if arm.from_label)
    ordered: list[Arm] = []
    listed: set[str] = set()
    for edge_id in document.phase_order:
        if edge_id in by_edge and edge_id not in listed:
            ordered.append(by_edge[edge_id])
            listed.add(edge_id)
    ordered.extend(
        sorted(
            (arm for arm in entering if arm.edge_id not in listed),
            key=_arm_order_key,
        )
    )

    phases: list[Phase] = []
    warnings: list[str] = []
    for arm in ordered:
        movements = movements_by_edge.get(arm.edge_id)
        if not movements:
            continue

        name = (arm.name or "").strip() or None
        if name is None:
            label = arm.from_label
            if label is not None and label_counts[label] == 1:
                name = COMPASS_NAMES[label]
            else:
                name = f"Arm {arm.edge_id}"
                warnings.append(_naming_warning(arm))

        phases.append(
            Phase(
                id=f"p{len(phases) + 1}",
                name=name,
                movements=tuple(movements),
            )
        )

    return phases, warnings


def default_phases(
    net, junction_id: str, document: Intersection | None = None
) -> PhasePlan:
    """One phase per kept entering arm of the curated intersection.

    With no stored curation (`document` ``None``) the default curation of
    `junction_id` is used: every incoming edge that has at least one movement
    toward a kept exit becomes a phase, named by compass label or
    ``"Arm <edge-id>"``. Arms with no real movements get no phase (a green light
    would have nothing to serve) and are noted in ``warnings``.
    """
    _node(net, junction_id)  # the plain error for an unknown junction
    if document is None:
        document = default_intersection(net, center_junctions=junction_id)

    phases, naming_warnings = phases_from_curation(document, net)
    plan = plan_from_phases(
        net, junction_id, phases, source="default", document=document
    )
    return PhasePlan(
        phases=plan.phases,
        unassigned=plan.unassigned,
        warnings=tuple(dict.fromkeys(naming_warnings + list(plan.warnings))),
        source="default",
    )


def plan_from_phases(
    net,
    junction_id: str,
    phases: list[Phase] | tuple[Phase, ...],
    source: Literal["stored", "default"] = "stored",
    document: Intersection | None = None,
) -> PhasePlan:
    """Attach the leftovers and warnings to an already-valid phase list.

    Also used for the default plan, so ``unassigned``/``warnings`` have one
    definition everywhere. Movements listed in no phase are reported (and are
    never green); an approach with no real movements, or whose movements are
    all unassigned, is noted in ``warnings``. With a curated `document`, only
    its kept entering arms and movements are considered — an excluded or
    internal edge is never reported, never green (Task C.1).
    """
    if document is None:
        node = _node(net, junction_id)
        approaches = _ordered_approaches(node)
        by_edge = _movements_by_edge(net, junction_id)
    else:
        entering = sorted(
            (arm for arm in curated_arms(document, net) if arm.role == "entering"),
            key=_arm_order_key,
        )
        approaches = [(arm.edge_id, arm.from_label) for arm in entering]
        by_edge = {}
        for movement in curated_movements(document, net):
            by_edge.setdefault(movement.from_edge_id, []).append(
                (movement.from_edge_id, movement.to_edge_id)
            )

    assigned = {movement for phase in phases for movement in phase.movements}
    unassigned = [
        movement
        for movement in _ordered_movements(approaches, by_edge)
        if movement not in assigned
    ]

    warnings: list[str] = []
    for edge_id, _label in approaches:
        movements = by_edge.get(edge_id, [])
        if not movements:
            warnings.append(
                f"approach {edge_id} has no real movements and gets no phase"
            )
        elif all(movement not in assigned for movement in movements):
            warnings.append(
                f"approach {edge_id} has no movements in this phase plan — "
                "it never gets green"
            )

    return PhasePlan(
        phases=tuple(phases),
        unassigned=tuple(unassigned),
        warnings=tuple(dict.fromkeys(warnings)),
        source=source,
    )


# --- Validation -------------------------------------------------------------


def validate_phases(net, junction_id: str, phases: list[Phase] | tuple[Phase, ...]) -> None:
    """Check a full phase list against the junction's real movements.

    Raises `PhaseValidationError` with a plain-language message (and, for
    unknown movements, the valid list as details). The single-approach rule is
    the safety invariant: every movement of a phase must share one from-edge.
    """
    if not phases:
        raise PhaseValidationError(
            "the phase plan is empty — a phase plan needs at least one phase"
        )

    node = _node(net, junction_id)
    approaches = _ordered_approaches(node)
    by_edge = _movements_by_edge(net, junction_id)
    ordered = _ordered_movements(approaches, by_edge)
    valid_movements = set(ordered)

    seen_ids: set[str] = set()
    seen_movements: dict[Movement, str] = {}

    for phase in phases:
        if phase.id in seen_ids:
            raise PhaseValidationError(
                f"phase id {phase.id!r} is used more than once"
            )
        seen_ids.add(phase.id)

        if not phase.movements:
            raise PhaseValidationError(
                f"phase {phase.id!r} has no movements — every phase must serve "
                "at least one movement"
            )

        first_edge = phase.movements[0][0]
        for movement in phase.movements:
            if movement not in valid_movements:
                raise PhaseValidationError(
                    f"movement {_format_movement(movement)} does not exist at "
                    f"junction {junction_id!r}",
                    [f"valid movements: {_format_valid_movements(ordered)}"],
                )
            previous = seen_movements.get(movement)
            if previous == phase.id:
                raise PhaseValidationError(
                    f"movement {_format_movement(movement)} appears more than "
                    f"once in phase {phase.id!r}"
                )
            if previous is not None:
                raise PhaseValidationError(
                    f"movement {_format_movement(movement)} appears in more "
                    f"than one phase ({previous!r} and {phase.id!r})"
                )
            seen_movements[movement] = phase.id
            if movement[0] != first_edge:
                raise PhaseValidationError(
                    f"a phase serves one approach — move "
                    f"{_format_movement(movement)} to its own phase"
                )


# --- Approach keys ----------------------------------------------------------


def valid_approach_keys(net, junction_id: str) -> list[str]:
    """The keys that address this junction's approaches.

    Unambiguous compass labels first (N, E, S, W), then ``edge:<id>`` for every
    incoming edge. A label shared by two arms is omitted because it would be
    ambiguous; those arms are addressable only by edge key.
    """
    node = _node(net, junction_id)
    approaches = _ordered_approaches(node)
    label_counts = Counter(label for _edge_id, label in approaches if label)

    keys: list[str] = []
    for _edge_id, label in approaches:
        if label is not None and label_counts[label] == 1 and label not in keys:
            keys.append(label)
    edge_ids = sorted(edge_id for edge_id, _label in approaches)
    keys.extend(f"{EDGE_KEY_PREFIX}{edge_id}" for edge_id in edge_ids)
    return keys


def approach_key(net, junction_id: str, key: str) -> str:
    """Resolve an approach key to the incoming edge id at `junction_id`.

    Accepts a compass label (``"N"``) or an explicit ``edge:<edge-id>`` key.
    Raises `ApproachKeyError` with the valid keys listed when the key names no
    approach or a compass label is shared by two arms.
    """
    node = _node(net, junction_id)
    approaches = _ordered_approaches(node)
    label_by_edge = dict(approaches)
    label_counts = Counter(label for _edge_id, label in approaches if label)
    valid_keys = valid_approach_keys(net, junction_id)
    tail = f"; valid approach keys: {', '.join(valid_keys) or '(none)'}"

    cleaned = (key or "").strip()
    if cleaned.startswith(EDGE_KEY_PREFIX):
        edge_id = cleaned[len(EDGE_KEY_PREFIX):]
        if edge_id in label_by_edge:
            return edge_id
        raise ApproachKeyError(
            f"approach key {cleaned!r} does not name an incoming edge of "
            f"junction {junction_id!r}{tail}"
        )

    matched = [
        edge_id
        for edge_id, label in approaches
        if label is not None and label == cleaned
    ]
    if len(matched) == 1:
        return matched[0]
    if len(matched) > 1:
        raise ApproachKeyError(
            f"approach label {cleaned!r} is ambiguous at junction "
            f"{junction_id!r} (shared by {', '.join(sorted(matched))}); use "
            f"edge:<edge-id>{tail}"
        )
    raise ApproachKeyError(
        f"approach label {cleaned!r} is not an approach of junction "
        f"{junction_id!r}{tail}"
    )


# --- Storage ----------------------------------------------------------------


def phases_path(project_dir: Path | str) -> Path:
    """``<project>/net/phases.json``."""
    return Path(project_dir) / PHASES_REL


def load_phases(path: Path | str) -> list[Phase] | None:
    """Read a stored phase plan; ``None`` when the file does not exist.

    A malformed file raises rather than being treated as "no plan": silently
    replacing a human's plan with the default would hide the corruption
    (AGENTS.md §14, no silent fallbacks).
    """
    path = Path(path)
    if not path.is_file():
        return None

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read the phase plan {path}: {exc}") from exc

    if not isinstance(payload, dict) or not isinstance(payload.get("phases"), list):
        raise ValueError(
            f"the phase plan {path} must be an object with a 'phases' list"
        )

    phases: list[Phase] = []
    for index, item in enumerate(payload["phases"], start=1):
        where = f"phase {index} of {path}"
        if not isinstance(item, dict):
            raise ValueError(f"{where} must be an object")
        phase_id = item.get("id")
        name = item.get("name")
        movements = item.get("movements")
        if not isinstance(phase_id, str) or not phase_id:
            raise ValueError(f"{where} needs a non-empty string 'id'")
        if not isinstance(name, str) or not name:
            raise ValueError(f"{where} needs a non-empty string 'name'")
        if not isinstance(movements, list):
            raise ValueError(f"{where} needs a 'movements' list")
        parsed: list[Movement] = []
        for movement in movements:
            if (
                not isinstance(movement, list)
                or len(movement) != 2
                or not all(isinstance(part, str) and part for part in movement)
            ):
                raise ValueError(
                    f"{where} has a movement that is not a "
                    "[from_edge, to_edge] pair of ids: {movement!r}"
                )
            parsed.append((movement[0], movement[1]))
        phases.append(Phase(id=phase_id, name=name, movements=tuple(parsed)))

    return phases


def save_phases(path: Path | str, phases: list[Phase] | tuple[Phase, ...]) -> Path:
    """Write ``{"phases": [...]}`` to `path`, creating its folder if needed.

    Written beside the target and moved into place, so a crash mid-write cannot
    leave a half-written plan behind.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"phases": [phase.to_dict() for phase in phases]}
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    temporary.replace(path)
    return path
