"""The five plain-XML network edits of AGENTS.md section 8 (Task 3.5).

Every edit is an operation on the **untouched** OSM-derived plain network
(`<project>/net/plain/base.{nod,edg,con,tll,typ}.xml`, written once by
`build_from_osm`). `apply_ops` copies that base into a scratch directory, patches
the copy in order and never writes back to the base: the project's net is always
a pure function of (base, ops list). The caller rebuilds the patched copy with
`app.sim.build_net.rebuild_from_plain` — that rebuild IS the validation, so the
API only publishes a network after netconvert accepted it.

The closed set of edits is AGENTS.md section 8 exactly:

* `set_lane_count`   — rewrite `numLanes` on an edge (1..8).
* `set_speed`        — rewrite `speed` on an edge (m/s in the file, 5..100 km/h).
* `toggle_one_way`   — remove the reverse twin (forward direction wins) or
  re-add one, mirroring `from`/`to`, `numLanes`, `speed`, `type`, `priority` and
  `disallow` (toggle rule in the function docstring).
* `set_turn_permission` — remove the `<connection>` entries between two edges
  (a ban). Re-allowing is intentionally a no-op: the API always receives the
  **complete** ops list, so dropping the ban op restores the turn.
* `set_junction_type` — delegate to the Phase-2 `app.optimize.tls.
  set_junction_type` (signal programs, `.tll` cleanup and read-back check are
  its job; this module only reuses it).

Two decisions are made here rather than invented silently:

* **Street symmetry.** `set_lane_count` and `set_speed` also apply to the edge's
  reverse twin when one exists, because the two directions of one street are the
  same road: a two-lane northbound arm with a one-lane southbound arm is almost
  always an import artefact, not a design. Edits stay deterministic either way
  (same op, same base, same result) and the response says what was mirrored.
* **Structural edits invalidate signal programs.** Removing or adding an edge
  changes the junction's link indices, so a stored `.tll` program would describe
  links that no longer exist. `toggle_one_way` therefore drops the program of
  every junction whose connections changed (via Phase-2 `tls._remove_tls_entries`)
  and netconvert regenerates a default program at rebuild. Dropping a *derived*
  default program is safe; the optimizer's plans are written separately.

All messages are plain language (AGENTS.md section 8): they name the id the user
can see in the editor and say what to do next, never a stack trace.
"""

from __future__ import annotations

import copy
import math
import shutil
from pathlib import Path
from xml.etree import ElementTree

from app.optimize import tls
from app.sim.build_net import PLAIN_SUFFIXES, SumoError

# Bounds from docs/api.md (`EditOp`): the editor only offers values SUMO can
# build and a human can justify. Kept here as well as in the API schema so this
# module is safe to call from scripts too.
LANE_COUNT_MIN = 1
LANE_COUNT_MAX = 8
SPEED_KMH_MIN = 5.0
SPEED_KMH_MAX = 100.0
JUNCTION_TYPES = ("traffic_light", "priority", "unregulated")

SUPPORTED_OPS = (
    "set_lane_count",
    "set_speed",
    "toggle_one_way",
    "set_turn_permission",
    "set_junction_type",
)


class EditError(Exception):
    """One op cannot be applied; `message` is shown to the user as-is.

    `details` carries extra machine-readable lines (netconvert output for a
    delegated junction-type rebuild, for example); it is empty for the plain
    validation errors this module raises itself.
    """

    def __init__(self, message: str, details: list[str] | None = None):
        self.message = message
        self.details = list(details) if details is not None else []
        super().__init__(message)


# --- Plain-file helpers -----------------------------------------------------


def _plain_path(prefix: Path, suffix: str) -> Path:
    """`<prefix>.<suffix>.xml` — the naming netconvert's plain output uses."""
    return Path(f"{prefix}.{suffix}.xml")


def _load(prefix: Path, suffix: str, what: str) -> tuple[ElementTree.ElementTree, Path]:
    """Parse one plain file, or say plainly that the stored base is incomplete."""
    path = _plain_path(prefix, suffix)
    if not path.exists():
        raise EditError(
            f"the stored network base has no {what} file ({path.name}) — rebuild "
            "the project network before editing it"
        )
    return ElementTree.parse(path), path


def _write(tree: ElementTree.ElementTree, path: Path) -> None:
    """Write a plain file as UTF-8 XML (netconvert reads it back directly)."""
    tree.write(path, encoding="utf-8", xml_declaration=True)


def _edges(root: ElementTree.Element) -> list[ElementTree.Element]:
    return root.findall("edge")


def _find_edge(root: ElementTree.Element, edge_id: str) -> ElementTree.Element:
    """The `<edge id=...>` element, or a plain error naming the id."""
    for edge in _edges(root):
        if edge.get("id") == edge_id:
            return edge
    raise EditError(
        f"edge {edge_id!r} does not exist in this network — refresh the map view"
    )


def _find_edge_or_none(
    root: ElementTree.Element, edge_id: str
) -> ElementTree.Element | None:
    for edge in _edges(root):
        if edge.get("id") == edge_id:
            return edge
    return None


def _reverse_id(edge_id: str) -> str:
    """The id netconvert gives the opposite direction of the same street."""
    return edge_id[1:] if edge_id.startswith("-") else f"-{edge_id}"


def _copy_plain(plain_prefix: Path, dest_prefix: Path) -> None:
    """Copy every plain file of `plain_prefix` to `dest_prefix` (never in place)."""
    dest_prefix.parent.mkdir(parents=True, exist_ok=True)
    for suffix in PLAIN_SUFFIXES:
        source = _plain_path(plain_prefix, suffix)
        if source.exists():
            shutil.copy2(source, _plain_path(dest_prefix, suffix))


def _remove_connections(prefix: Path, removed_edge_ids: set[str]) -> list[str]:
    """Drop every `<connection>` that starts or ends on a removed edge.

    netconvert refuses a connection that names an unknown edge, and a marker like
    `<connection from="-202"/>` ("this edge has no movements") would otherwise
    survive the edge it describes. Returns human notes about what was dropped.
    """
    con_path = _plain_path(prefix, "con")
    if not con_path.exists():
        return []

    tree = ElementTree.parse(con_path)
    root = tree.getroot()
    dropped = 0
    for connection in list(root.findall("connection")):
        if (
            connection.get("from") in removed_edge_ids
            or connection.get("to") in removed_edge_ids
        ):
            root.remove(connection)
            dropped += 1
    if dropped:
        _write(tree, con_path)
        names = ", ".join(repr(edge_id) for edge_id in sorted(removed_edge_ids))
        return [f"dropped {dropped} turn connection(s) that used edge(s) {names}"]
    return []


def _drop_stale_programs(prefix: Path, junctions: set[str]) -> list[str]:
    """Remove stored signal programs for junctions whose links changed.

    A `.tll` program is a state string indexed by link, so adding or removing an
    edge makes it describe the wrong movements. Phase-2 `tls._remove_tls_entries`
    is imported rather than copied (docs/tasks/phase-3.md Task 3.5: reuse `tls`,
    do not edit it); netconvert then regenerates a default program for a junction
    that is still a traffic light.
    """
    tll_path = _plain_path(prefix, "tll")
    if not tll_path.exists():
        return []

    program_ids = {
        logic.get("id") for logic in ElementTree.parse(tll_path).getroot().findall("tlLogic")
    }
    affected = sorted(
        junction for junction in junctions if junction and junction in program_ids
    )
    for junction_id in affected:
        tls._remove_tls_entries(prefix, junction_id)
    return [
        f"removed the stored signal program for junction {junction_id!r}: its "
        "links changed, so netconvert will generate a fresh default program"
        for junction_id in affected
    ]


# --- Op 1: lane count -------------------------------------------------------


def set_lane_count(plain_prefix, edge_id: str, count: int) -> list[str]:
    """Set `numLanes` on `edge_id`, and on its reverse twin when there is one.

    The twin is updated too so both directions of a two-way street keep the same
    lane count (see the module docstring for why that is the sane default).
    Returns notes naming the twin when it was changed.
    """
    if isinstance(count, bool) or not isinstance(count, int):
        raise EditError(f"the lane count must be a whole number (got {count!r})")
    if not LANE_COUNT_MIN <= count <= LANE_COUNT_MAX:
        raise EditError(
            f"the lane count must be between {LANE_COUNT_MIN} and "
            f"{LANE_COUNT_MAX} (got {count})"
        )

    tree, path = _load(Path(plain_prefix), "edg", "edge")
    root = tree.getroot()
    edge = _find_edge(root, edge_id)
    edge.set("numLanes", str(count))

    notes: list[str] = []
    twin_id = _reverse_id(edge_id)
    twin = _find_edge_or_none(root, twin_id)
    if twin is not None:
        twin.set("numLanes", str(count))
        notes.append(
            f"edge {twin_id!r} also has {count} lane(s): both directions of a "
            "two-way street keep the same lane count"
        )

    _write(tree, path)
    return notes


# --- Op 2: speed limit ------------------------------------------------------


def set_speed(plain_prefix, edge_id: str, speed_kmh: float) -> list[str]:
    """Set an edge's speed limit; the plain file stores it in m/s.

    The reverse twin is updated too, for the same two-way-street reason as
    `set_lane_count`. `speed_kmh` is validated before any file is touched.
    """
    try:
        speed = float(speed_kmh)
    except (TypeError, ValueError):
        raise EditError(f"the speed limit must be a number (got {speed_kmh!r})") from None
    if not math.isfinite(speed) or not SPEED_KMH_MIN <= speed <= SPEED_KMH_MAX:
        raise EditError(
            f"the speed limit must be between {SPEED_KMH_MIN:g} and "
            f"{SPEED_KMH_MAX:g} km/h (got {speed_kmh!r})"
        )

    tree, path = _load(Path(plain_prefix), "edg", "edge")
    root = tree.getroot()
    edge = _find_edge(root, edge_id)
    # netconvert's plain `speed` attribute is metres per second; two decimals
    # keep the rebuilt `speed_kmh` within 0.02 km/h of the requested value.
    speed_ms = f"{speed / 3.6:.2f}"
    edge.set("speed", speed_ms)

    notes: list[str] = []
    twin_id = _reverse_id(edge_id)
    twin = _find_edge_or_none(root, twin_id)
    if twin is not None:
        twin.set("speed", speed_ms)
        notes.append(
            f"edge {twin_id!r} also has a {speed:g} km/h limit: both directions "
            "of a two-way street keep the same speed"
        )

    _write(tree, path)
    return notes


# --- Op 3: one-way toggle ---------------------------------------------------


def toggle_one_way(plain_prefix, edge_id: str) -> list[str]:
    """Make a street one-way in `edge_id`'s direction, or two-way again.

    Toggle rule (deterministic, so the full ops list always replays the same):

    * **Reverse twin exists** (a two-way street): the twin is removed, so the
      street keeps exactly the direction of `edge_id`. Turning `"201"` into a
      one-way keeps southbound traffic into the junction and drops the
      northbound twin `"-201"`; passing `"-201"` does the opposite.
    * **No reverse twin** (already one-way): a twin is added by mirroring the
      edge's `from`/`to` (swapped), `numLanes`, `speed`, `type`, `priority` and
      `disallow`, i.e. the street becomes two-way again.

    Connections that used a removed edge are dropped, and signal programs for
    the junctions whose links changed are removed so netconvert regenerates
    them. Both are reported in the returned notes.
    """
    prefix = Path(plain_prefix)
    tree, path = _load(prefix, "edg", "edge")
    root = tree.getroot()
    edge = _find_edge(root, edge_id)
    twin_id = _reverse_id(edge_id)
    twin = _find_edge_or_none(root, twin_id)

    from_node = edge.get("from", "")
    to_node = edge.get("to", "")

    if twin is None:
        mirrored = copy.deepcopy(edge)
        mirrored.set("id", twin_id)
        mirrored.set("from", to_node)
        mirrored.set("to", from_node)
        root.insert(list(root).index(edge) + 1, mirrored)
        notes = [
            f"added reverse edge {twin_id!r} ({to_node} -> {from_node}): the "
            "street is two-way again"
        ]
    else:
        root.remove(twin)
        notes = [
            f"removed reverse edge {twin_id!r}: the street is now one-way in "
            f"the direction of edge {edge_id!r} ({from_node} -> {to_node})"
        ]

    _write(tree, path)
    notes += _remove_connections(prefix, {twin_id})
    notes += _drop_stale_programs(prefix, {from_node, to_node})
    return notes


# --- Op 4: turn permission --------------------------------------------------


def set_turn_permission(
    plain_prefix, from_edge: str, to_edge: str, allowed: bool
) -> list[str]:
    """Ban the movements `from_edge -> to_edge`, or document that allowing is a no-op.

    `allowed=False` removes every `<connection from="from_edge" to="to_edge">`
    from `.con.xml`, which is the ban. Re-allowing a turn is deliberately a
    **no-op**: the client always sends the complete ops list, so restoring a
    turn means sending the list without the ban op, and both the network and the
    stored list then match what the user sees. The returned note says so, and the
    HTTP response repeats it in its `notes` list.

    Both edge ids are checked even for the no-op case, so a stale map view still
    produces a plain "edge does not exist" error instead of a silent success.
    """
    prefix = Path(plain_prefix)
    tree, _ = _load(prefix, "edg", "edge")
    root = tree.getroot()
    _find_edge(root, from_edge)
    _find_edge(root, to_edge)

    if allowed:
        return [
            f"allowing the turn {from_edge!r} -> {to_edge!r} is a no-op: send the "
            "full ops list without the ban op to restore it"
        ]

    con_path = _plain_path(prefix, "con")
    if not con_path.exists():
        raise EditError(
            "this network has no turn-connection file, so there is no turn to "
            "ban — rebuild the project network first"
        )

    con_tree = ElementTree.parse(con_path)
    con_root = con_tree.getroot()
    banned = [
        connection
        for connection in con_root.findall("connection")
        if connection.get("from") == from_edge and connection.get("to") == to_edge
    ]
    if not banned:
        return [
            f"turns from {from_edge!r} to {to_edge!r} were already banned — "
            "nothing to change"
        ]

    for connection in banned:
        con_root.remove(connection)
    _write(con_tree, con_path)
    return [
        f"banned {len(banned)} connection(s) from {from_edge!r} to {to_edge!r} "
        "(their movements are gone from this network)"
    ]


# --- Op 5: junction type ----------------------------------------------------


def set_junction_type(plain_prefix, junction_id: str, jtype: str, workdir) -> list[str]:
    """Change one junction's control type by delegating to Phase-2 `tls`.

    `app.optimize.tls.set_junction_type` copies the plain files into a scratch
    directory, patches the node, strips stale `.tll`/connection signal entries,
    rebuilds and reads the type back — all of that behaviour is reused here, not
    re-implemented (docs/tasks/phase-3.md Task 3.5). Its rebuilt plain files are
    copied back over this module's working copy so later ops see the change.

    The `unregulated` type is accepted as-is: netconvert is the authority on
    junction types, and if it rejects or renames one the error is reported
    plainly instead of being replaced by a different type.
    """
    if jtype not in JUNCTION_TYPES:
        options = ", ".join(repr(option) for option in JUNCTION_TYPES)
        raise EditError(f"junction type must be one of {options} (got {jtype!r})")

    prefix = Path(plain_prefix)
    tree, _ = _load(prefix, "nod", "node")
    root = tree.getroot()
    if not any(
        node.get("id") == junction_id for node in root.findall("node")
    ):
        raise EditError(
            f"junction {junction_id!r} does not exist in this network — refresh "
            "the map view"
        )

    workdir = Path(workdir)
    step_dir = workdir / "junction-type"
    try:
        tls.set_junction_type(prefix, junction_id, jtype, step_dir)
    except SumoError as exc:
        details = [line for line in exc.stderr_tail.splitlines() if line.strip()]
        raise EditError(
            f"netconvert rejected junction {junction_id!r} as {jtype!r}",
            details or ["(netconvert printed nothing on stderr)"],
        ) from exc
    except (ValueError, RuntimeError, FileNotFoundError) as exc:
        raise EditError(
            f"junction {junction_id!r} could not be changed to {jtype!r}: {exc}"
        ) from exc

    step_prefix = step_dir / prefix.name
    for suffix in PLAIN_SUFFIXES:
        source = _plain_path(step_prefix, suffix)
        if source.exists():
            shutil.copy2(source, _plain_path(prefix, suffix))

    return [f"junction {junction_id!r} is now {jtype!r}"]


# --- Op list ----------------------------------------------------------------


def _describe(op: dict) -> str:
    """The op name for an error message, even when it is missing or not a string."""
    name = op.get("op") if isinstance(op, dict) else None
    return repr(name) if name is not None else "(missing 'op')"


def _apply_one(prefix: Path, workdir: Path, op: dict) -> list[str]:
    """Dispatch one already-indexed op to its patcher."""
    name = op.get("op")
    if name == "set_lane_count":
        return set_lane_count(prefix, str(op["edge_id"]), op["count"])
    if name == "set_speed":
        return set_speed(prefix, str(op["edge_id"]), op["speed_kmh"])
    if name == "toggle_one_way":
        return toggle_one_way(prefix, str(op["edge_id"]))
    if name == "set_turn_permission":
        return set_turn_permission(
            prefix, str(op["from_edge"]), str(op["to_edge"]), bool(op["allowed"])
        )
    if name == "set_junction_type":
        return set_junction_type(
            prefix, str(op["junction_id"]), str(op["jtype"]), workdir
        )
    options = ", ".join(SUPPORTED_OPS)
    raise EditError(f"unknown op {name!r}; supported ops are {options}")


def apply_ops(plain_prefix, workdir, ops: list[dict]) -> list[str]:
    """Copy the plain base into `workdir` and apply `ops` there, in order.

    The base at `plain_prefix` is only ever read, never written. `workdir` ends
    up holding `<plain_prefix.name>.{nod,edg,con,tll,typ}.xml` — the caller
    rebuilds that prefix with `rebuild_from_plain` and publishes the result.

    The first op that fails stops the run. Its error message is prefixed with the
    1-based op number and the op name, e.g. ``op 2 (set_speed): edge 'X' does not
    exist…``, so the user knows exactly which row of the ops list to fix.
    Returns the notes of all ops (mirrored twins, removed twins, no-op turn
    restores) for the HTTP response.
    """
    plain_prefix = Path(plain_prefix)
    workdir = Path(workdir)
    if not isinstance(ops, list):
        raise EditError("the ops value must be a list of edit operations")

    work_prefix = workdir / plain_prefix.name
    _copy_plain(plain_prefix, work_prefix)

    notes: list[str] = []
    for index, op in enumerate(ops, start=1):
        if not isinstance(op, dict):
            raise EditError(f"op {index}: each op must be an object, got {type(op).__name__}")
        try:
            notes.extend(_apply_one(work_prefix, workdir, op))
        except EditError as exc:
            raise EditError(
                f"op {index} ({_describe(op)}): {exc.message}", exc.details
            ) from exc
        except KeyError as exc:
            raise EditError(
                f"op {index} ({_describe(op)}): missing field {exc.args[0]!r}"
            ) from exc
    return notes
