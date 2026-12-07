"""Intersection curation: centre junction(s), arm names/roles and phase order.

The curated intersection of one project (addendum curation, Task C.1) is stored
at ``<project>/net/intersection.json``::

    {"center_junctions": ["1"],
     "edges": {"201": {"name": "X Street", "role": "entering"}, ...},
     "phase_order": ["201", "204"]}

Everything downstream derives from this document:

* `kept_edges` — the entering/exiting edge sets, with excluded and internal
  edges removed. An edge is internal when both its junctions are centre nodes
  (a long/merged intersection like the ANDAR PPO network is several joined
  nodes, and the edges between them are not arms).
* `arms` — every kept edge touching the centre, with its lane count and
  compass label fallback (``None`` for a diagonal arm). Excluded edges stay in
  the document (so an editor can show them) but are not arms.
* `movements` — the junction's real movements, filtered to kept entering ->
  kept exiting edges only.
* Phases are built from `arms` + `movements` in `app.optimize.phases`.

With nothing stored, `default_intersection` proposes the centre (largest
junction network-wide, or the project's selected junction) and derives roles
from edge direction, so the editor always opens with something sensible.

Roles are ``"entering"``, ``"exiting"`` and ``"excluded"``. An edge missing
from ``edges`` is simply not kept: the curation is a full description, never a
delta, so nothing is silently re-added.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

from app.sim.network import (
    Movement,
    approach_label_or_none,
    exit_label_or_none,
    junction_movements,
)

# The curation lives beside the built network (docs/api.md).
INTERSECTION_REL = Path("net") / "intersection.json"

# Valid arm roles, in the order the UI offers them.
VALID_ROLES = ("entering", "exiting", "excluded")

# Deterministic arm ordering: entering, exiting, excluded; compass sides first.
_ROLE_ORDER = {"entering": 0, "exiting": 1, "excluded": 2}
_LABEL_ORDER = {"N": 0, "E": 1, "S": 2, "W": 3}


@dataclass(frozen=True)
class EdgeCuration:
    """One curated edge: the human name (or ``None``) and its role."""

    name: str | None = None
    role: str = "entering"

    def to_dict(self) -> dict:
        return {"name": self.name, "role": self.role}


@dataclass(frozen=True)
class Intersection:
    """The curated intersection document (docs/api.md GET/POST /intersection)."""

    center_junctions: tuple[str, ...] = ()
    edges: dict[str, EdgeCuration] = field(default_factory=dict)
    phase_order: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "center_junctions": list(self.center_junctions),
            "edges": {
                edge_id: entry.to_dict() for edge_id, entry in self.edges.items()
            },
            "phase_order": list(self.phase_order),
        }

    @classmethod
    def from_dict(cls, payload, where: str = "the intersection") -> "Intersection":
        """Parse the stored/API shape; plain errors for a malformed document."""
        if not isinstance(payload, dict):
            raise ValueError(f"{where} must be a JSON object")

        centres = payload.get("center_junctions", [])
        if not isinstance(centres, list) or not all(
            isinstance(item, str) and item.strip() for item in centres
        ):
            raise ValueError(
                f"{where} needs a 'center_junctions' list of junction ids"
            )

        raw_edges = payload.get("edges", {})
        if not isinstance(raw_edges, dict):
            raise ValueError(f"{where} needs an 'edges' object keyed by edge id")
        edges: dict[str, EdgeCuration] = {}
        for edge_id, entry in raw_edges.items():
            if not isinstance(edge_id, str) or not edge_id.strip():
                raise ValueError(f"{where} has an empty edge id")
            if not isinstance(entry, dict):
                raise ValueError(f"edge {edge_id!r} of {where} must be an object")
            name = entry.get("name")
            if name is not None and not isinstance(name, str):
                raise ValueError(
                    f"edge {edge_id!r} of {where} has a name that is not text"
                )
            role = entry.get("role")
            if not isinstance(role, str):
                raise ValueError(
                    f"edge {edge_id!r} of {where} needs a role "
                    f"({' / '.join(VALID_ROLES)})"
                )
            edges[edge_id] = EdgeCuration(name=name, role=role)

        order = payload.get("phase_order", [])
        if not isinstance(order, list) or not all(
            isinstance(item, str) and item.strip() for item in order
        ):
            raise ValueError(f"{where} needs a 'phase_order' list of edge ids")

        return cls(
            center_junctions=tuple(item.strip() for item in centres),
            edges=edges,
            phase_order=tuple(item.strip() for item in order),
        )


@dataclass(frozen=True)
class Arm:
    """One edge touching the curated centre (docs/api.md `arms`)."""

    edge_id: str
    name: str | None
    role: str
    lanes: int
    from_label: str | None


@dataclass(frozen=True)
class KeptEdges:
    """The kept edges: excluded and internal edges are already removed."""

    entering: tuple[str, ...]
    exiting: tuple[str, ...]


# --- Geometry helpers -------------------------------------------------------


def _centre_ids(document: Intersection) -> frozenset[str]:
    return frozenset(document.center_junctions)


def _is_internal(edge, centre: frozenset[str]) -> bool:
    """True when both endpoints are centre nodes: a joint, never an arm."""
    return (
        edge.getFromNode().getID() in centre
        and edge.getToNode().getID() in centre
    )


def _touches_centre(edge, centre: frozenset[str]) -> bool:
    return (
        edge.getFromNode().getID() in centre
        or edge.getToNode().getID() in centre
    )


def _arm_label(edge, centre: frozenset[str]) -> str | None:
    """Compass label fallback of an arm, ``None`` when it is diagonal."""
    if edge.getToNode().getID() in centre:
        # The traffic comes from the arm into the centre: approach label.
        return approach_label_or_none(edge)
    return exit_label_or_none(edge)


def _largest_junction(net) -> str:
    """The junction with the most real incoming edges (id breaks ties)."""
    best: tuple[tuple[int, str], str] | None = None
    for node in net.getNodes():
        junction_id = node.getID()
        if junction_id.startswith(":"):
            continue
        incoming = [
            edge for edge in node.getIncoming() if not edge.getID().startswith(":")
        ]
        key = (-len(incoming), junction_id)
        if best is None or key < best[0]:
            best = (key, junction_id)
    if best is None:
        raise ValueError("the network has no junction to use as an intersection centre")
    return best[1]


# --- Defaults ---------------------------------------------------------------


def default_intersection(
    net, center_junctions: str | Sequence[str] | None = None
) -> Intersection:
    """Propose a curation for `net`: the centre and direction-derived roles.

    ``center_junctions`` is the project's selected junction (a single id or a
    multi-junction centre). When omitted, the junction with the most incoming
    edges network-wide is used. Roles: an edge whose to-junction is a centre
    node is ``entering``, one whose from-junction is a centre node is
    ``exiting``; edges between centre nodes are internal and never arms.
    Names start ``None`` and the phase order is empty (natural order).
    """
    if center_junctions is None:
        centres = (_largest_junction(net),)
    elif isinstance(center_junctions, str):
        centres = (center_junctions,)
    else:
        centres = tuple(center_junctions)

    for junction_id in centres:
        if not net.hasNode(junction_id):
            raise ValueError(f"junction {junction_id!r} is not in this network")
    centre = frozenset(centres)

    edges: dict[str, EdgeCuration] = {}
    for edge in net.getEdges():
        edge_id = edge.getID()
        if edge_id.startswith(":") or not _touches_centre(edge, centre):
            continue
        if _is_internal(edge, centre):
            continue
        role = "entering" if edge.getToNode().getID() in centre else "exiting"
        edges[edge_id] = EdgeCuration(name=None, role=role)

    return Intersection(
        center_junctions=centres, edges=edges, phase_order=()
    )


def load_or_default(
    path: Path | str, net, center_junctions: str | Sequence[str] | None = None
) -> Intersection:
    """The stored curation, or a fresh default when nothing is stored yet."""
    stored = load_intersection(path)
    if stored is not None:
        return stored
    return default_intersection(net, center_junctions=center_junctions)


# --- Derivations ------------------------------------------------------------


def arm_tokens(arm_list: Sequence[Arm]) -> dict[str, str]:
    """The token each entering arm is addressed by, keyed by edge id.

    The canonical token is the arm name when it is unique, else its compass
    label when that is unambiguous, else ``edge:<id>``. Tokens are unique, so
    every demand row (which carries a token) can be routed back to exactly one
    edge — the same map decides the demand labels and the optimizer's PCU rates
    (Tasks C.2/C.3), so both sides can never drift apart.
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
            label_counts[arm.from_label] = label_counts.get(arm.from_label, 0) + 1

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


def kept_edges(document: Intersection, net) -> KeptEdges:
    """The kept entering/exiting edge ids (sorted, excluded/internal removed)."""
    centre = _centre_ids(document)
    entering: list[str] = []
    exiting: list[str] = []

    for edge_id, entry in document.edges.items():
        if entry.role not in ("entering", "exiting"):
            continue
        if not net.hasEdge(edge_id):
            continue  # validate_intersection reports unknown ids
        edge = net.getEdge(edge_id)
        if _is_internal(edge, centre) or not _touches_centre(edge, centre):
            continue
        target = entering if entry.role == "entering" else exiting
        target.append(edge_id)

    return KeptEdges(entering=tuple(sorted(entering)), exiting=tuple(sorted(exiting)))


def arms(document: Intersection, net) -> list[Arm]:
    """Every **kept** edge touching the centre, ordered role then compass side.

    Excluded and internal edges are not arms (Task C.1); the full curation
    document still carries the excluded entries so an editor can show them.
    """
    centre = _centre_ids(document)
    collected: list[Arm] = []

    for edge_id, entry in document.edges.items():
        if entry.role == "excluded":
            continue
        if not net.hasEdge(edge_id):
            continue  # validate_intersection reports unknown ids
        edge = net.getEdge(edge_id)
        if _is_internal(edge, centre) or not _touches_centre(edge, centre):
            continue
        collected.append(
            Arm(
                edge_id=edge_id,
                name=entry.name,
                role=entry.role,
                lanes=edge.getLaneNumber(),
                from_label=_arm_label(edge, centre),
            )
        )

    collected.sort(
        key=lambda arm: (
            _ROLE_ORDER.get(arm.role, len(_ROLE_ORDER)),
            _LABEL_ORDER.get(arm.from_label, len(_LABEL_ORDER))
            if arm.from_label is not None
            else len(_LABEL_ORDER),
            arm.edge_id,
        )
    )
    return collected


def arm_token_map(net, document: Intersection) -> dict[str, str]:
    """Every **kept** arm's token, keyed by edge id (entering and exiting).

    Entering tokens are exactly `arm_tokens` of the kept entering arms, so they
    are the same tokens a demand row carries and the optimizer's PCU rates use.
    Exiting arms follow the same rule (name, else compass label, else
    ``edge:<id>``) but never take a token an entering arm already owns: a
    collision falls back to the always-unique ``edge:<id>``. Metrics and GEH
    therefore address an arm by the name the human stored, never by the raw
    OSM edge id.
    """
    arm_list = arms(document, net)
    tokens = arm_tokens([arm for arm in arm_list if arm.role == "entering"])
    used = set(tokens.values())
    for arm in arm_list:
        if arm.role != "exiting":
            continue
        name = (arm.name or "").strip()
        candidate = name or arm.from_label or f"edge:{arm.edge_id}"
        if candidate in used:
            candidate = f"edge:{arm.edge_id}"
        tokens[arm.edge_id] = candidate
        used.add(candidate)
    return tokens


def movements(document: Intersection, net) -> list[Movement]:
    """The real movements between kept entering and kept exiting edges only."""
    kept = kept_edges(document, net)
    entering = set(kept.entering)
    exiting = set(kept.exiting)

    seen: set[tuple[str, str]] = set()
    collected: list[Movement] = []
    for junction_id in document.center_junctions:
        for movement in junction_movements(net, junction_id):
            if movement.from_edge_id not in entering:
                continue
            if movement.to_edge_id not in exiting:
                continue
            key = (movement.from_edge_id, movement.to_edge_id)
            if key in seen:
                continue
            seen.add(key)
            collected.append(movement)
    return collected


# --- Warnings ---------------------------------------------------------------


def arm_warnings(arm_list: Sequence[Arm]) -> list[str]:
    """Plain notes for arms that still need a human action (docs/api.md).

    Only a **kept entering** arm with neither a name nor a compass label needs
    action: demand rows and plans must be able to address it. A named arm, an
    excluded edge and an exit arm are silent — the name is the human's answer,
    an excluded edge is not part of the intersection, and exits carry no demand.
    """
    warnings: list[str] = []
    entering = [arm for arm in arm_list if arm.role == "entering"]
    for arm in entering:
        if (arm.name or "").strip():
            continue
        if arm.from_label is None:
            warnings.append(
                f"arm {arm.edge_id} has no compass label and no name — name it "
                f"(or use 'edge:{arm.edge_id}' in your CSV) so demand and plans "
                "can refer to it."
            )
    if not entering:
        warnings.append(
            "no entering arm is kept — mark at least one arm as entering before "
            "uploading counts"
        )
    return warnings


# --- Validation -------------------------------------------------------------


def validate_intersection(net, document: Intersection) -> None:
    """Check a full curation document; raise ``ValueError`` with plain text.

    Rules (docs/api.md POST /intersection): centre junction ids exist, edges
    touch the centre and carry a valid role, and ``phase_order`` lists only kept
    entering edges.
    """
    if not document.center_junctions:
        raise ValueError(
            "the intersection needs at least one centre junction — click the "
            "junction dot(s) that form it"
        )

    seen_junctions: set[str] = set()
    for junction_id in document.center_junctions:
        if junction_id in seen_junctions:
            raise ValueError(f"junction {junction_id!r} is listed more than once")
        seen_junctions.add(junction_id)
        if not net.hasNode(junction_id):
            raise ValueError(f"junction {junction_id!r} is not in this network")

    centre = _centre_ids(document)
    centre_text = ", ".join(document.center_junctions)
    valid_roles = " / ".join(VALID_ROLES)
    for edge_id, entry in document.edges.items():
        if not net.hasEdge(edge_id):
            raise ValueError(f"edge {edge_id!r} is not in this network")
        if entry.role not in VALID_ROLES:
            raise ValueError(
                f"edge {edge_id!r} has an unknown role {entry.role!r}; valid "
                f"roles are {valid_roles}"
            )
        edge = net.getEdge(edge_id)
        if _is_internal(edge, centre):
            continue
        if not _touches_centre(edge, centre):
            raise ValueError(
                f"edge {edge_id!r} does not touch the centre junction(s) "
                f"{centre_text}; only edges at the intersection can be curated"
            )

    entering = set(kept_edges(document, net).entering)
    listed: set[str] = set()
    for edge_id in document.phase_order:
        if edge_id in listed:
            raise ValueError(f"phase_order lists {edge_id!r} more than once")
        listed.add(edge_id)
        if edge_id not in entering:
            raise ValueError(
                f"phase_order names {edge_id!r}, which is not a kept entering "
                "edge of this intersection; only entering arms can be ordered"
            )


# --- Storage ----------------------------------------------------------------


def intersection_path(project_dir: Path | str) -> Path:
    """``<project>/net/intersection.json``."""
    return Path(project_dir) / INTERSECTION_REL


def load_intersection(path: Path | str) -> Intersection | None:
    """Read a stored curation; ``None`` when the file does not exist.

    A malformed file raises rather than being treated as "no curation": silently
    replacing a human's names/roles with the default would hide the corruption
    (AGENTS.md §14).
    """
    path = Path(path)
    if not path.is_file():
        return None

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read the intersection curation {path}: {exc}") from exc

    return Intersection.from_dict(payload, where=f"the intersection curation {path}")


def save_intersection(path: Path | str, document: Intersection) -> Path:
    """Write the curation atomically (beside the target, then replace)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(document.to_dict(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    temporary.replace(path)
    return path
