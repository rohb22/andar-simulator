"""Tests for the TLS program writer and enforcer variant net (Task 2.8, P.3).

All networks are built in pytest's `tmp_path` from the committed fixture with
`build_from_osm`; nothing is written under `data/`. The fixture's junction "1"
is `priority` (Phase 1, Task 1.2), so the traffic-light branch is exercised by
converting it with `set_junction_type` first, exactly as Task 2.8 step 6 says.

Observed fixture geometry (Phase 1, Task 1.5): approach edges 201 = N,
202 = E, 203 = S, 204 = W, one lane each. A traffic light therefore controls
4 approaches x 3 movements (L/T/R) = 12 links, ordered 0-2 (201/N), 3-5
(202/E), 6-8 (203/S), 9-11 (204/W); within an approach netconvert orders the
links right, through, left (so 0 = R, 1 = T, 2 = L for 201).

The addendum task P.3 plan serves **one approach per phase**. The tests write
the movements out explicitly (no geometry helper), so a phase's green can be
asserted link by link. The three-phase plan below deliberately leaves W (204)
out of every phase: its links must stay red and the writer must say so in a
warning instead of failing.

The smoke test at the end runs `sumo` for 60 s on the written program: the two
defects this writer had (a reused programID and priority left turns against an
opposing through) are invisible in the XML and only SUMO can show them. A
single-approach phase has no opposing green, so ALL of its turns — lefts
included — get `G` and SUMO must not report an "Unsafe green phase".
"""

from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree

import pytest

from app import config
from app.demand.flows import build_flows, load_rows_naive
from app.optimize.tls import (
    WrittenProgram,
    enforcer_net,
    junction_type,
    read_tls_meta,
    set_junction_type,
    write_program_additional,
)
from app.optimize.webster import TimingPhase, TimingPlan
from app.sim.build_net import build_from_osm
from app.sim.network import load_net
from app.sim.run import SimRunner
from app.sim.vtypes import write_vtypes

FIXTURE_OSM = Path(__file__).resolve().parent / "fixtures" / "crossing.osm.xml"
DEMAND_CSV = Path(__file__).resolve().parent / "fixtures" / "demand_sample.csv"
JUNCTION_ID = "1"

# Fresh program id the writer must use (never the net's own program id).
FRESH_PROGRAM_ID = "andar_plan"

# netconvert's `<connection dir>` value -> the L/T/R movement it means.
_DIR_TO_TURN = {"l": "L", "s": "T", "r": "R", "t": "T"}

# The fixture's real movements, spelled out: (from_edge, to_edge) per approach,
# in netconvert's per-approach link order (right, through, left).
LINK_INDICES_BY_APPROACH = {
    "201": (0, 1, 2),  # N
    "202": (3, 4, 5),  # E
    "203": (6, 7, 8),  # S
    "204": (9, 10, 11),  # W
}
MOVEMENTS = {
    "201": [("201", "-202"), ("201", "-203"), ("201", "-204")],  # L, T, R
    "202": [("202", "-203"), ("202", "-204"), ("202", "-201")],
    "203": [("203", "-204"), ("203", "-201"), ("203", "-202")],
    "204": [("204", "-201"), ("204", "-202"), ("204", "-203")],
}

# Three single-approach phases (N, E, S), 30/20/10 s green. W has no phase.
PHASE_GREENS = (30, 20, 10)
PHASE_EDGES = ("201", "202", "203")
PHASE_NAMES = ("Northbound", "Eastbound", "Southbound")
UNASSIGNED_EDGE = "204"

# 30 + 3 + 1 + 20 + 3 + 1 + 10 + 3 + 1
THREE_PHASE_CYCLE_S = sum(PHASE_GREENS) + len(PHASE_GREENS) * int(
    config.YELLOW_S + config.ALL_RED_S
)


def _build(tmp_path: Path) -> tuple[Path, Path]:
    """Build the fixture once: returns (net path, plain prefix)."""
    net_dir = tmp_path / "net"
    plain_prefix = tmp_path / "plain" / "base"
    return build_from_osm(FIXTURE_OSM, net_dir, plain_prefix), plain_prefix


def _single_approach_plan(edges=PHASE_EDGES, names=PHASE_NAMES, greens=PHASE_GREENS):
    """A `TimingPlan` with one green phase per edge, movements written out."""
    return TimingPlan(
        cycle_s=sum(greens) + len(greens) * int(config.YELLOW_S + config.ALL_RED_S),
        cycle_source="operator",
        yellow_s=config.YELLOW_S,
        all_red_s=config.ALL_RED_S,
        phases=[
            TimingPhase(
                name=name,
                green_s=green,
                movements=[list(movement) for movement in MOVEMENTS[edge]],
            )
            for edge, name, green in zip(edges, names, greens)
        ],
        min_green_s=config.MIN_GREEN_S,
        max_cycle_s=config.MAX_CYCLE_S,
    )


def _turn_by_link(net_path: Path) -> dict[int, str]:
    """L/T/R per controlled link, read from netconvert's own `dir` attribute.

    Deliberately independent of the plan: the test checks the writer's output
    against the network's own movement description.
    """
    root = ElementTree.parse(net_path).getroot()
    return {
        int(connection.get("linkIndex")): _DIR_TO_TURN[connection.get("dir")]
        for connection in root.findall("connection")
        if connection.get("tl") == JUNCTION_ID
        and connection.get("linkIndex") is not None
        and connection.get("dir") in _DIR_TO_TURN
    }


def _traffic_light_net(tmp_path: Path) -> Path:
    """Build the fixture and convert junction 1 to a traffic light."""
    _net_path, plain_prefix = _build(tmp_path)
    return set_junction_type(
        plain_prefix, JUNCTION_ID, "traffic_light", tmp_path / "tl"
    )


def test_three_single_approach_phases_write_one_green_each(tmp_path: Path) -> None:
    net_path, plain_prefix = _build(tmp_path)

    # The base net is unsignalized: no program, no controlled links.
    base_meta = read_tls_meta(net_path, JUNCTION_ID)
    assert junction_type(net_path, JUNCTION_ID) == "priority"
    assert base_meta["tl_id"] is None
    assert base_meta["program_id"] is None
    assert base_meta["link_edges"] == {}
    assert base_meta["link_to_edges"] == {}

    # Step 6(a): convert to a traffic light; netconvert creates a default program.
    tl_net = set_junction_type(
        plain_prefix, JUNCTION_ID, "traffic_light", tmp_path / "tl"
    )
    assert junction_type(tl_net, JUNCTION_ID) == "traffic_light"

    meta = read_tls_meta(tl_net, JUNCTION_ID)
    assert meta["junction_type"] == "traffic_light"
    assert meta["tl_id"] == "1"
    assert meta["program_id"] == "0"  # netconvert's default program id
    # 4 approaches x 3 movements (L/T/R) x 1 lane = 12 controlled links, each
    # carrying BOTH ends (the plan's movements are (from, to) pairs).
    assert len(meta["link_edges"]) == 12
    assert set(meta["link_edges"]) == set(range(12))
    assert len(meta["link_to_edges"]) == 12
    assert set(meta["link_to_edges"]) == set(range(12))

    plan = _single_approach_plan()
    assert plan.cycle_s == THREE_PHASE_CYCLE_S == 72
    written = write_program_additional(
        tl_net, JUNCTION_ID, plan, tmp_path / "program.add.xml"
    )
    assert isinstance(written, WrittenProgram)
    assert written.path.is_file()
    # W (204) belongs to no phase: 3 movements stay red, reported not fatal.
    assert written.warnings == (
        "3 movements have no phase — they never get green",
    )

    root = ElementTree.parse(written.path).getroot()
    assert root.tag == "additional"
    logic = root.find("tlLogic")
    assert logic is not None
    # Same junction id, but a FRESH program id: SUMO 1.26 refuses an additional
    # program reusing the net's own (id, programID) pair ("Another logic with id
    # '1' and programID '0' exists"). The last loaded program is the active one.
    assert logic.get("id") == meta["tl_id"] == "1"
    assert logic.get("programID") == FRESH_PROGRAM_ID
    assert logic.get("programID") != meta["program_id"]
    assert logic.get("type") == "static"

    phases = logic.findall("phase")
    # One green, one yellow and one all-red per declared phase, in plan order.
    assert len(phases) == 3 * len(plan.phases) == 9
    durations = [float(phase.get("duration")) for phase in phases]
    assert durations == [30, 3, 1, 20, 3, 1, 10, 3, 1]
    assert sum(durations) == plan.cycle_s

    states = [phase.get("state") for phase in phases]
    assert [len(state) for state in states] == [12] * 9
    assert states == [
        "GGGrrrrrrrrr",  # N green: every turn of 201 (links 0-2), lefts G too
        "yyyrrrrrrrrr",  # N yellow
        "rrrrrrrrrrrr",  # all-red
        "rrrGGGrrrrrr",  # E green (links 3-5)
        "rrryyyrrrrrr",  # E yellow
        "rrrrrrrrrrrr",  # all-red
        "rrrrrrGGGrrr",  # S green (links 6-8)
        "rrrrrryyyrrr",  # S yellow
        "rrrrrrrrrrrr",  # all-red
    ]
    # Single-approach phasing greets one approach's turns together, so there is
    # no opposing through link to yield to: G everywhere the phase serves, never
    # a permissive `g` (docs/assumptions.md C1).
    assert "g" not in "".join(states)
    assert set("".join(states)) <= {"G", "y", "r"}

    turns = _turn_by_link(tl_net)
    assert turns == {
        0: "R", 1: "T", 2: "L", 3: "R", 4: "T", 5: "L",
        6: "R", 7: "T", 8: "L", 9: "R", 10: "T", 11: "L",
    }
    for phase_index, edge in enumerate(PHASE_EDGES):
        green_state = states[phase_index * 3]
        yellow_state = states[phase_index * 3 + 1]
        red_state = states[phase_index * 3 + 2]
        served = set(LINK_INDICES_BY_APPROACH[edge])
        for index in served:
            # Left turns (index 2, 5, 8) included: `G`, not `g`.
            assert green_state[index] == "G"
            assert yellow_state[index] == "y"
        for index in set(range(12)) - served:
            assert green_state[index] == "r"
            assert yellow_state[index] == "r"
        assert red_state == "r" * 12


def test_movements_with_no_phase_stay_red_and_are_reported(tmp_path: Path) -> None:
    net_path = _traffic_light_net(tmp_path)
    plan = _single_approach_plan(
        edges=("201", "202"), names=("Northbound", "Eastbound"), greens=(30, 20)
    )

    written = write_program_additional(
        net_path, JUNCTION_ID, plan, tmp_path / "partial.add.xml"
    )

    # S (203) and W (204) are in no phase: 6 movements, reported not fatal.
    assert written.warnings == (
        "6 movements have no phase — they never get green",
    )

    phases = ElementTree.parse(written.path).getroot().find("tlLogic").findall("phase")
    assert len(phases) == 6
    states = [phase.get("state") for phase in phases]
    for state in states:
        for index in LINK_INDICES_BY_APPROACH[UNASSIGNED_EDGE]:
            assert state[index] == "r"
    # The phases that ARE declared still work.
    assert states[0] == "GGGrrrrrrrrr"
    assert states[3] == "rrrGGGrrrrrr"


def test_a_phase_spanning_two_approaches_raises(tmp_path: Path) -> None:
    net_path = _traffic_light_net(tmp_path)
    plan = _single_approach_plan()
    # A programming error: N's through plus E's through in one phase would
    # green two approaches at once — the exact unsafe case the plan forbids.
    plan.phases[0].movements = [
        ["201", "-203"],
        ["202", "-204"],
    ]
    out_path = tmp_path / "bad.add.xml"

    with pytest.raises(ValueError, match="a phase serves one approach"):
        write_program_additional(net_path, JUNCTION_ID, plan, out_path)
    assert not out_path.exists()


def test_set_junction_type_back_to_priority_removes_the_program(
    tmp_path: Path,
) -> None:
    net_path, plain_prefix = _build(tmp_path)

    # First create a real program by converting the fixture to a traffic light.
    tl_net = set_junction_type(
        plain_prefix, JUNCTION_ID, "traffic_light", tmp_path / "tl"
    )
    assert read_tls_meta(tl_net, JUNCTION_ID)["tl_id"] == "1"

    # Simulate an imported signalized base: put that program into the plain tll
    # file, so a priority rebuild MUST strip it. (netconvert refuses to load a
    # program for a non-signal junction — verified: "Cannot load traffic light
    # program for unknown id '1'".) The base node type stays priority, so the
    # type change itself is also exercised below.
    tll_path = Path(f"{plain_prefix}.tll.xml")
    tll_tree = ElementTree.parse(tll_path)
    tll_tree.getroot().append(deepcopy(ElementTree.parse(tl_net).getroot().find(
        "tlLogic[@id='1']"
    )))
    tll_tree.write(tll_path, encoding="utf-8", xml_declaration=True)
    assert ElementTree.parse(tll_path).getroot().find("tlLogic[@id='1']") is not None

    # Step 6(b): priority rebuild must survive (i.e. the tll entry was removed)
    # and must produce a junction with no signal program.
    priority_net = set_junction_type(
        plain_prefix, JUNCTION_ID, "priority", tmp_path / "back"
    )
    assert junction_type(priority_net, JUNCTION_ID) == "priority"

    root = ElementTree.parse(priority_net).getroot()
    assert [
        logic.get("id") for logic in root.findall("tlLogic")
        if logic.get("id") == JUNCTION_ID
    ] == []
    assert [
        connection.get("tl")
        for connection in root.findall("connection")
        if connection.get("tl") == JUNCTION_ID
    ] == []
    assert read_tls_meta(priority_net, JUNCTION_ID)["link_edges"] == {}

    # The workdir copy lost the entry; the project's plain base keeps it (this
    # function must never edit the base network in place).
    copied_tll = tmp_path / "back" / f"{plain_prefix.name}.tll.xml"
    assert ElementTree.parse(copied_tll).getroot().find("tlLogic[@id='1']") is None
    assert ElementTree.parse(tll_path).getroot().find("tlLogic[@id='1']") is not None
    # The original base net is untouched too.
    assert junction_type(net_path, JUNCTION_ID) == "priority"


def test_enforcer_net_returns_usable_meta_for_both_branches(tmp_path: Path) -> None:
    net_path, plain_prefix = _build(tmp_path)
    plan = _single_approach_plan()

    # Branch 1: the fixture is priority, so enforcer_net must convert it.
    converted = enforcer_net(
        net_path, plain_prefix, JUNCTION_ID, tmp_path / "enforcer_from_priority"
    )
    assert converted["net_path"] == tmp_path / "enforcer_from_priority" / "net.net.xml"
    assert converted["net_path"] != net_path
    assert junction_type(converted["net_path"], JUNCTION_ID) == "traffic_light"
    assert converted["meta"]["junction_type"] == "traffic_light"
    assert converted["meta"]["program_id"] is not None
    assert len(converted["meta"]["link_edges"]) == 12

    # The converted net is immediately usable by the program writer.
    written = write_program_additional(
        converted["net_path"], JUNCTION_ID, plan, tmp_path / "enforcer.add.xml"
    )
    program = ElementTree.parse(written.path).getroot().find("tlLogic")
    assert program is not None
    # Fresh program id, so loading this file adds a program instead of being
    # rejected as a duplicate (Task 2.13 root fix).
    assert program.get("programID") == FRESH_PROGRAM_ID
    assert program.get("programID") != converted["meta"]["program_id"]
    assert len(program.findall("phase")) == 3 * len(plan.phases)

    # Branch 2: an already-signalized junction must be used as-is (no rebuild).
    tl_net = set_junction_type(
        plain_prefix, JUNCTION_ID, "traffic_light", tmp_path / "tl"
    )
    as_is = enforcer_net(tl_net, plain_prefix, JUNCTION_ID, tmp_path / "unused")
    assert as_is["net_path"] == tl_net
    assert as_is["meta"]["junction_type"] == "traffic_light"
    assert as_is["meta"]["program_id"] is not None
    assert len(as_is["meta"]["link_edges"]) == 12


def test_written_program_runs_in_sumo_without_collisions(tmp_path: Path) -> None:
    """60 s SUMO smoke run: the XML alone cannot prove the plan is loadable.

    Task 2.13 found two two-phase writer defects that only a real run exposes:

    * reusing the net's own ``programID`` → SUMO 1.26 exits with
      "Another logic with id '1' and programID '0' exists";
    * giving left turns priority ``G`` against an opposing through ``G`` →
      junction collisions (``--collision.check-junctions``).

    Task P.3 makes left turns safe differently: a phase serves one approach, so
    there is no opposing green and every turn takes ``G``. SUMO must load that
    without an "Unsafe green phase" warning, and the run must stay collision-
    and teleport-free (AGENTS.md §13).
    """
    net_path, plain_prefix = _build(tmp_path)
    tl_net = set_junction_type(
        plain_prefix, JUNCTION_ID, "traffic_light", tmp_path / "tl"
    )
    written = write_program_additional(
        tl_net, JUNCTION_ID, _single_approach_plan(), tmp_path / "program.add.xml"
    )

    # Phase-1 demand and vtypes, the same inputs `test_run_sim` uses.
    net = load_net(tl_net)
    vtypes_path = write_vtypes(tmp_path / "vtypes.add.xml")
    routes_path = build_flows(
        net,
        JUNCTION_ID,
        load_rows_naive(DEMAND_CSV),
        tmp_path / "routes.rou.xml",
        begin_s=0,
        end_s=60,
    )

    output = SimRunner().run(
        net_path=tl_net,
        routes_path=routes_path,
        additional_paths=[vtypes_path, written.path],
        out_dir=tmp_path / "run",
        seed=3,
        begin_s=0,
        end_s=60,
    )

    assert output.returncode == 0
    assert "Another logic" not in output.stderr_tail, output.stderr_tail
    # No `g` is written at all: the single-approach phase has no opposing green,
    # so SUMO never needs a permissive movement.
    assert "Unsafe green phase" not in output.stderr_tail, output.stderr_tail
    # AGENTS.md §13: no teleport, and the one-approach greens must not collide.
    assert output.teleports == 0, output.stderr_tail
    assert output.collisions == 0, output.stderr_tail
