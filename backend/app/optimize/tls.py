"""Traffic-light program writer and enforcer variant network (Task 2.8).

The optimizer produces a `TimingPlan` whose phases are single-approach greens
(addendum Task P.2/P.3). To *simulate* that plan this module has to do one of
two things:

* **Signalized junction:** add the planned split as a program in an `.add.xml`.
  `write_program_additional` writes a `<tlLogic>` with a **fresh** program id
  (`andar_plan`), never the net's own: SUMO 1.26 rejects an additional-file
  program that reuses an existing `(id, programID)` pair with "Another logic
  with id … exists", and it activates the last program loaded, so the plan
  takes effect without any program switching.
* **Unsignalized junction:** there is no signal to override, so the junction is
  first converted to `traffic_light` in a scratch copy of the plain network
  (`set_junction_type`, rebuilt with `rebuild_from_plain`), which makes
  netconvert generate a default program. `write_program_additional` then adds
  the plan's fresh program on top of it. This is how ANDAR's human-executable
  enforcer plans are checked in microsimulation (AGENTS.md §9).

Phase grouping is the stored plan, never guessed from edge names or geometry.
Every phase serves exactly one approach (`docs/assumptions.md` C1), so
`write_program_additional` builds one green phase per `plan.phases[i]`: a
controlled link is green (`G`) if and only if its `(from_edge, to_edge)`
movement belongs to that phase, and every other link is red (`r`). One
approach green at a time means its turns cannot meet an opposing green
movement, so **all** of the phase's links — left turns included — get priority
`G`. There is no permissive `g`: PH field drivers do not reliably yield, so the
plan must never depend on yielding (AGENTS.md §9, `docs/assumptions.md` C1).

After each green phase the writer emits that phase's yellow (`y` on the same
links, `r` elsewhere) and an all-red (`r` everywhere), in the declared order.
Controlled links that belong to no phase stay red in every phase and are
reported in the returned warnings — reported, never fatal.

The single-approach invariant is asserted at write time through the P.1
validator (`app.optimize.phases.validate_phases`): a phase grouping movements
from two approaches would turn two approaches green together, which is exactly
the unsafe case this design forbids, so a violation raises plainly. That is a
programming error (a malformed plan), not user input.

A plan whose phases declare no movements (the legacy two-phase `TimingPlan`
from `webster_two_phase`) greens nothing: its links are all reported as having
no phase. Addendum Task P.4 wires the optimizer to the stored single-approach
plan; until then such a plan produces an all-red program, which the warning
makes visible.

Assumptions worth stating (recorded in `docs/assumptions.md` by the task that
owns them):

* Phase order is the plan's declared order, one interchange per phase: green,
  yellow, all-red, then the next phase.
* Clearance times come from the plan itself (`TimingPlan.yellow_s` /
  `TimingPlan.all_red_s`, which Task 2.6 filled from `app.config`), so a plan
  and the program written from it can never drift apart.
"""

import shutil
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

from app.optimize.phases import Phase, validate_phases
from app.sim.build_net import PLAIN_SUFFIXES, rebuild_from_plain
from app.sim.network import load_net

# Program id of every plan written into an additional file. Deliberately fresh
# (never the net's own program id): SUMO 1.26 refuses an additional-file program
# that reuses an existing `(id, programID)` pair ("Another logic with id '1' and
# programID '0' exists"), and it activates the last program loaded.
PLAN_PROGRAM_ID = "andar_plan"

# Junction types that carry no signal program; converting to them must remove
# any traffic-light logic for that junction (Task 2.8 step 4).
UNSIGNALIZED_TYPES = ("priority", "unregulated")


def _find_junction(root: ElementTree.Element, net_path, junction_id: str):
    """Return the `<junction id=...>` element, with a plain error when absent."""
    for junction in root.findall("junction"):
        if junction.get("id") == junction_id:
            return junction
    raise ValueError(f"junction {junction_id!r} is not in {net_path}")


def _incoming_edges(junction: ElementTree.Element) -> set[str]:
    """Edge ids of the junction's incoming lanes (`incLanes` is `<edge>_<lane>`)."""
    return {
        lane.rsplit("_", 1)[0]
        for lane in junction.get("incLanes", "").split()
        if lane
    }


def junction_type(net_path, junction_id: str) -> str:
    """Return the junction's type as written in the `.net.xml`.

    Examples: ``"traffic_light"``, ``"priority"``, ``"unregulated"``. Raises a
    plain `ValueError` when the junction is not in the network.
    """
    net_path = Path(net_path)
    root = ElementTree.parse(net_path).getroot()
    junction = _find_junction(root, net_path, junction_id)
    return junction.get("type", "")


def read_tls_meta(net_path, junction_id: str) -> dict:
    """Read what a program writer needs to know about one junction.

    Returns a dict with:

    * ``junction_id`` / ``junction_type`` — as found in the net;
    * ``tl_id`` — the controlling `<tlLogic>` id (``None`` when the junction has
      no signal program, e.g. a priority junction);
    * ``program_id`` — the program id of the first matching `<tlLogic>`
      (``None`` without a program);
    * ``link_edges`` — ``{link_index: from_edge_id}`` for every controlled
      `<connection ... tl="ID" linkIndex="N">` at this junction;
    * ``link_to_edges`` — ``{link_index: to_edge_id}`` for the same links. The
      from edge alone cannot say whether a link is a left, through or right
      movement; pairing BOTH ends yields the ``(from_edge, to_edge)`` movement
      the plan lists.

    A junction without a program is not an error here (callers inspect it before
    deciding whether to convert); `write_program_additional` is what refuses to
    write a program for it.
    """
    net_path = Path(net_path)
    root = ElementTree.parse(net_path).getroot()
    junction = _find_junction(root, net_path, junction_id)
    incoming = _incoming_edges(junction)

    tl_logics = root.findall("tlLogic")
    controls_this_junction = {
        connection.get("tl")
        for connection in root.findall("connection")
        if connection.get("from") in incoming and connection.get("tl")
    }
    selected = next(
        (logic for logic in tl_logics if logic.get("id") == junction_id), None
    )
    if selected is None:
        selected = next(
            (logic for logic in tl_logics if logic.get("id") in controls_this_junction),
            None,
        )

    link_edges: dict[int, str] = {}
    link_to_edges: dict[int, str] = {}
    if selected is not None:
        tl_id = selected.get("id")
        for connection in root.findall("connection"):
            link_index = connection.get("linkIndex")
            if connection.get("tl") != tl_id or link_index is None:
                continue
            if connection.get("from") not in incoming:
                continue
            link_edges[int(link_index)] = connection.get("from")
            link_to_edges[int(link_index)] = connection.get("to")
    else:
        tl_id = None

    return {
        "junction_id": junction_id,
        "junction_type": junction.get("type", ""),
        "tl_id": tl_id,
        "program_id": selected.get("programID") if selected is not None else None,
        "link_edges": link_edges,
        "link_to_edges": link_to_edges,
    }


@dataclass(frozen=True)
class WrittenProgram:
    """A written program: its path plus the non-fatal warnings.

    ``warnings`` reports things the plan must be honest about without failing
    the write — today, controlled links that no phase ever greens. Callers that
    only need the file use ``.path``.
    """

    path: Path
    warnings: tuple[str, ...] = ()


def _seconds(value) -> str:
    """Format a duration as an integer when it is whole, else as a decimal."""
    number = float(value)
    return str(int(number)) if number.is_integer() else str(number)


def _phase_models(plan) -> list[Phase]:
    """Adapt the plan's timing phases to the P.1 `Phase` shape.

    A `TimingPhase` carries the name and the movements but no id (Webster only
    knows the split), so ids are positional here. The writer reads
    `phase.name` / `phase.movements` only — never a street grouping.
    """
    return [
        Phase(
            id=f"p{index + 1}",
            name=str(phase.name),
            movements=tuple(tuple(movement) for movement in phase.movements),
        )
        for index, phase in enumerate(plan.phases)
    ]


def _uncovered_warning(count: int) -> str:
    """Plain warning for controlled movements that no phase serves."""
    noun = "movement" if count == 1 else "movements"
    verb = "has" if count == 1 else "have"
    pronoun = "it never gets green" if count == 1 else "they never get green"
    return f"{count} {noun} {verb} no phase — {pronoun}"


def write_program_additional(
    net_path, junction_id: str, plan, out_path
) -> WrittenProgram:
    """Write the plan as one green/yellow/all-red group per phase.

    The program id is the fresh `PLAN_PROGRAM_ID`, never the net's own: SUMO
    1.26 refuses a second logic with the same `(id, programID)` pair
    ("Another logic with id … exists") and activates the last program loaded, so
    the plan takes effect with no switching (Task 2.8, corrected in Task 2.13).

    One green phase per `plan.phases[i]`, in declared order (addendum Task
    P.3): a controlled link is ``"G"`` if and only if its
    ``(from_edge, to_edge)`` movement belongs to that phase, every other link is
    ``"r"``. A phase serves one approach, so there is no opposing green and all
    of its turns (lefts included) take priority ``"G"`` — no permissive ``g``
    (`docs/assumptions.md` C1). Each green is followed by that phase's ``"y"``
    (same links, ``"r"`` elsewhere) and an all-red (``"r"`` everywhere), with
    the plan's own clearance times.

    The single-approach rule is asserted with the P.1 validator
    (`validate_phases`) — a phase mixing two approaches would green both at
    once, which is a programming error and raises plainly.

    Returns a `WrittenProgram`; its ``warnings`` names controlled movements that
    belong to no phase (they stay red and never get green) — reported, never
    fatal.
    """
    net_path = Path(net_path)
    meta = read_tls_meta(net_path, junction_id)
    if meta["tl_id"] is None or meta["program_id"] is None:
        raise ValueError(
            f"junction {junction_id!r} in {net_path} has no traffic-light "
            "program — convert it to a traffic light first "
            "(set_junction_type / enforcer_net)"
        )

    link_edges = meta["link_edges"]
    link_to_edges = meta["link_to_edges"]
    link_count = len(link_edges)
    if link_count == 0:
        raise ValueError(
            f"junction {junction_id!r} in {net_path} controls no links — "
            "there is no usable traffic-light program to add a plan to"
        )
    expected_indices = set(range(link_count))
    if set(link_edges) != expected_indices:
        raise ValueError(
            f"junction {junction_id!r} link indices are {sorted(link_edges)!r}, "
            f"not the contiguous range 0..{link_count - 1}"
        )

    phases = _phase_models(plan)
    if not phases:
        raise ValueError(
            f"the plan for junction {junction_id!r} has no phases — "
            "there is nothing to write"
        )

    net = load_net(net_path)
    # A phase that declares no movement greens nothing, so it cannot violate
    # the single-approach rule; its links are reported by the warning below
    # (this is the legacy two-phase plan until Task P.4 wires the stored one).
    declared = [phase for phase in phases if phase.movements]
    if declared:
        validate_phases(net, junction_id, declared)

    # The movement a controlled link serves, keyed by BOTH ends: one approach
    # has a left, a through and a right link, so the from edge alone cannot say
    # which is which.
    link_movements = [
        (link_edges[index], link_to_edges[index]) for index in range(link_count)
    ]
    movements_by_phase = [set(phase.movements) for phase in phases]
    covered = set().union(*movements_by_phase)

    def state(active_movements: set, active: str) -> str:
        """`active` on links serving the phase's movements, `r` elsewhere."""
        return "".join(
            active if movement in active_movements else "r"
            for movement in link_movements
        )

    states: list[str] = []
    durations: list[float] = []
    for timing_phase, movements in zip(plan.phases, movements_by_phase):
        states.append(state(movements, "G"))
        states.append(state(movements, "y"))
        states.append("r" * link_count)
        durations.extend([timing_phase.green_s, plan.yellow_s, plan.all_red_s])

    for phase_state in states:
        if len(phase_state) != link_count:
            # Defensive: the generator above cannot produce this, but SUMO's
            # error message for a wrong-length state string is unhelpful.
            raise AssertionError(
                f"state {phase_state!r} has length {len(phase_state)}, expected "
                f"{link_count} controlled links"
            )

    warnings: list[str] = []
    uncovered = {movement for movement in link_movements if movement not in covered}
    if uncovered:
        warnings.append(_uncovered_warning(len(uncovered)))

    additional = ElementTree.Element("additional")
    # The `id` is required by SUMO's additional-file schema; it is the tlLogic id
    # read from the net. `programID` is always fresh, so SUMO adds this program
    # instead of rejecting a duplicate and activates it (last loaded wins).
    tl_logic = ElementTree.SubElement(
        additional,
        "tlLogic",
        {
            "id": meta["tl_id"],
            "type": "static",
            "programID": PLAN_PROGRAM_ID,
        },
    )
    for duration, phase_state in zip(durations, states):
        ElementTree.SubElement(
            tl_logic,
            "phase",
            {"duration": _seconds(duration), "state": phase_state},
        )

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ElementTree.ElementTree(additional).write(
        out_path, encoding="utf-8", xml_declaration=True
    )
    return WrittenProgram(path=out_path, warnings=tuple(warnings))


def _remove_tls_entries(plain_prefix: Path, junction_id: str) -> None:
    """Strip traffic-light logic for `junction_id` from plain `.tll`/`.con` files.

    netconvert refuses to load a `.tll.xml` program for a junction that is not a
    traffic light ("Cannot load traffic light program for unknown id"), so the
    entries (and any `tl=` references that would rebuild a signal) must go before
    a priority/unregulated rebuild.
    """
    tll_path = Path(f"{plain_prefix}.tll.xml")
    if tll_path.exists():
        tree = ElementTree.parse(tll_path)
        root = tree.getroot()
        removed = False
        for logic in list(root.findall("tlLogic")):
            if logic.get("id") == junction_id:
                root.remove(logic)
                removed = True
        if removed:
            tree.write(tll_path, encoding="utf-8", xml_declaration=True)

    con_path = Path(f"{plain_prefix}.con.xml")
    if con_path.exists():
        tree = ElementTree.parse(con_path)
        root = tree.getroot()
        changed = False
        for connection in root.findall("connection"):
            if connection.get("tl") != junction_id:
                continue
            del connection.attrib["tl"]
            connection.attrib.pop("linkIndex", None)
            changed = True
        if changed:
            tree.write(con_path, encoding="utf-8", xml_declaration=True)


def set_junction_type(plain_prefix, junction_id: str, jtype: str, workdir) -> Path:
    """Rebuild the network with one junction's type changed.

    The plain files at `plain_prefix` are copied into `workdir` (the project's
    base network is never modified), the node's `type` is set there, and
    `rebuild_from_plain` produces `workdir/net.net.xml`.

    For `traffic_light`, netconvert creates a default program automatically. For
    `priority`/`unregulated`, any plain traffic-light logic for the junction is
    removed first, otherwise netconvert would rebuild a signal (or refuse the
    program). The rebuilt net is read back and the type checked, so a silently
    ignored type change becomes a plain error.

    Returns the rebuilt `.net.xml` path. The type parameters are not validated
    against a fixed list: netconvert knows more junction types than this project
    uses, and an unknown type surfaces as a netconvert error.
    """
    plain_prefix = Path(plain_prefix)
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    dest_prefix = workdir / plain_prefix.name

    for suffix in PLAIN_SUFFIXES:
        source = Path(f"{plain_prefix}.{suffix}.xml")
        if source.exists():
            shutil.copy2(source, Path(f"{dest_prefix}.{suffix}.xml"))

    nod_path = Path(f"{dest_prefix}.nod.xml")
    if not nod_path.exists():
        raise FileNotFoundError(
            f"plain nodes file {nod_path} does not exist — expected the files "
            f"written by build_from_osm at prefix {plain_prefix}"
        )
    tree = ElementTree.parse(nod_path)
    root = tree.getroot()
    node = next(
        (element for element in root.findall("node") if element.get("id") == junction_id),
        None,
    )
    if node is None:
        raise ValueError(f"junction {junction_id!r} is not in {nod_path}")
    node.set("type", jtype)
    tree.write(nod_path, encoding="utf-8", xml_declaration=True)

    if jtype in UNSIGNALIZED_TYPES:
        _remove_tls_entries(dest_prefix, junction_id)

    net_path = workdir / "net.net.xml"
    rebuild_from_plain(dest_prefix, net_path)

    actual = junction_type(net_path, junction_id)
    if actual != jtype:
        raise RuntimeError(
            f"netconvert rebuilt junction {junction_id!r} as {actual!r}, not the "
            f"requested {jtype!r} — the junction type change did not take"
        )
    return net_path


def enforcer_net(net_path, plain_prefix, junction_id: str, workdir) -> dict:
    """Return a net with a traffic-light program for implementing enforcer plans.

    A signalized junction is used as-is; any other junction type is converted to
    `traffic_light` in `workdir` via `set_junction_type`, which gives it a default
    program. Returns ``{"net_path": Path, "meta": read_tls_meta(...)}`` so the
    caller can hand the net to `write_program_additional` immediately.
    """
    net_path = Path(net_path)
    if junction_type(net_path, junction_id) == "traffic_light":
        result_path = net_path
    else:
        result_path = set_junction_type(plain_prefix, junction_id, "traffic_light", workdir)

    meta = read_tls_meta(result_path, junction_id)
    if meta["tl_id"] is None or meta["program_id"] is None:
        raise ValueError(
            f"junction {junction_id!r} in {result_path} is not controllable: no "
            "traffic-light program was created (check the plain network)"
        )
    return {"net_path": result_path, "meta": meta}
