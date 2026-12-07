"""Traffic-light program writer and enforcer variant network (Task 2.8).

The optimizer produces a two-phase `TimingPlan` (Task 2.6). To *simulate* that
plan this module has to do one of two things:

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

Phase grouping is geometric, never guessed from edge names: each controlled
link's `from` edge gets a compass label from `app.sim.network.junction_approaches`
(Phase 1, Task 1.5), and N/S links form the NS phase while E/W links form the EW
phase. The two-phase shape itself is what Task 2.6 produces.

Assumptions worth stating (recorded in `docs/assumptions.md` by the task that
owns them):

* Left turns are served in their own street's green but are **permissive**
  (lowercase ``g``): they must yield to the opposing through movement, which
  has ``G``. Through/right movements get ``G``. This matches assumption C1
  ("permissive lefts") and is what keeps a left turn from colliding with the
  opposing through at the junction. A protected left would need its own phase,
  which the two-phase plan (Task 2.6) does not have.
* Phase order is always NS green, NS yellow, all-red, EW green, EW yellow,
  all-red, i.e. the plan is a fixed two-phase cycle, one interchange per street.
* Clearance times come from the plan itself (`TimingPlan.yellow_s` /
  `TimingPlan.all_red_s`, which Task 2.6 filled from `app.config`), so a plan
  and the program written from it can never drift apart.
"""

import shutil
from pathlib import Path
from xml.etree import ElementTree

from app.sim.build_net import PLAIN_SUFFIXES, rebuild_from_plain
from app.sim.network import junction_approaches, load_net, turn_pairs

# The two street groups, keyed by the compass labels of the sides traffic comes
# from (same grouping as `app.optimize.webster.NS_APPROACHES`). Geometry, not a
# tunable parameter, so it stays here.
NS_LABELS = ("N", "S")
EW_LABELS = ("E", "W")

# Program id of every plan written into an additional file. Deliberately fresh
# (never the net's own program id): SUMO 1.26 refuses an additional-file program
# that reuses an existing `(id, programID)` pair ("Another logic with id '1' and
# programID '0' exists"), and it activates the last program loaded.
PLAN_PROGRAM_ID = "andar_plan"

# Movements that may go with priority inside a green phase; a left turn gets the
# permissive `g` instead (assumption C1 — permissive lefts).
_PRIORITY_TURNS = ("T", "R")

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
      movement; joining BOTH ends with `app.sim.network.turn_pairs` does.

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


def _street_of_label(label: str) -> str:
    """Map a compass approach label to ``"NS"`` or ``"EW"``.

    `junction_approaches` may disambiguate duplicate labels as ``"N[edge]"``,
    so only the leading compass letter matters.
    """
    if label[:1] in NS_LABELS:
        return "NS"
    if label[:1] in EW_LABELS:
        return "EW"
    raise ValueError(
        f"approach label {label!r} is not N/E/S/W — only a four-arm intersection "
        "can be split into NS and EW phases (a diagonal arm needs a human decision)"
    )


def _green_for(plan, street: str) -> int:
    """Return the plan's green seconds for a street, with a plain error if absent."""
    for phase in plan.phases:
        if phase.street == street:
            return int(phase.green_s)
    raise ValueError(
        f"plan has no {street} green phase (found {[p.street for p in plan.phases]!r}); "
        "the TLS writer needs a two-phase NS/EW plan"
    )


def _seconds(value) -> str:
    """Format a duration as an integer when it is whole, else as a decimal."""
    number = float(value)
    return str(int(number)) if number.is_integer() else str(number)


def write_program_additional(net_path, junction_id: str, plan, out_path) -> Path:
    """Write the plan as a 6-phase `<tlLogic>` in a SUMO additional file.

    The program id is the fresh `PLAN_PROGRAM_ID`, never the net's own: SUMO
    1.26 refuses a second logic with the same `(id, programID)` pair
    ("Another logic with id … exists") and activates the last program loaded, so
    the plan takes effect with no switching (Task 2.8, corrected in Task 2.13).

    Phase order (Task 2.8): NS green, NS yellow, all-red, EW green, EW yellow,
    all-red, with durations ``[g_NS, yellow, all_red, g_EW, yellow, all_red]``.
    In a green phase every controlled link whose approach is on that street is
    active: ``"G"`` for its through/right movements and ``"g"`` for its left
    turns (permissive — they yield to the opposing through, assumption C1).
    Every other link is ``"r"``; a yellow phase uses ``"y"`` for the street that
    is ending. All-red is ``"r"`` everywhere.

    Raises a plain `ValueError` when the junction has no traffic-light program
    (convert it with `set_junction_type` / `enforcer_net` first), when the
    program's link indices are not a contiguous ``0..n-1`` range, when a
    controlled link is not one of the junction's L/T/R movements, or when the
    plan's phases do not cover both streets.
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

    net = load_net(net_path)
    labels_by_edge = {
        approach.edge_id: approach.label
        for approach in junction_approaches(net, junction_id)
    }
    # Turn classification is geometric and keyed on BOTH ends of the connection:
    # one approach has a left, a through and a right link, so the from edge alone
    # cannot identify them.
    turns = {
        (pair.from_edge_id, pair.to_edge_id): pair.turn
        for pair in turn_pairs(net, junction_id)
    }
    street_by_index = {}
    turn_by_index = {}
    for link_index, from_edge in link_edges.items():
        label = labels_by_edge.get(from_edge)
        if label is None:
            raise ValueError(
                f"controlled link {link_index} starts on edge {from_edge!r}, "
                "which is not an approach of the junction"
            )
        street_by_index[link_index] = _street_of_label(label)

        to_edge = link_to_edges[link_index]
        turn = turns.get((from_edge, to_edge))
        if turn is None:
            raise ValueError(
                f"controlled link {link_index} ({from_edge!r} -> {to_edge!r}) "
                "is not one of the junction's L/T/R movements — the network "
                "does not describe this connection as a movement"
            )
        turn_by_index[link_index] = turn

    def state(street: str | None, active: str) -> str:
        """`active` on links of `street` (all links when street is None)."""
        return "".join(
            active if street is None or street_by_index[i] == street else "r"
            for i in range(link_count)
        )

    def green(street: str) -> str:
        """`G` for the street's through/right links, `g` for its left turns."""

        def link_state(index: int) -> str:
            if street_by_index[index] != street:
                return "r"
            return "G" if turn_by_index[index] in _PRIORITY_TURNS else "g"

        return "".join(link_state(index) for index in range(link_count))

    durations = [
        _green_for(plan, "NS"),
        plan.yellow_s,
        plan.all_red_s,
        _green_for(plan, "EW"),
        plan.yellow_s,
        plan.all_red_s,
    ]
    states = [
        green("NS"),
        state("NS", "y"),
        state(None, "r"),
        green("EW"),
        state("EW", "y"),
        state(None, "r"),
    ]

    for phase_state in states:
        if len(phase_state) != link_count:
            # Defensive: the generator above cannot produce this, but SUMO's
            # error message for a wrong-length state string is unhelpful.
            raise AssertionError(
                f"state {phase_state!r} has length {len(phase_state)}, expected "
                f"{link_count} controlled links"
            )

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
    return out_path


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
