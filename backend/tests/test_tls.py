"""Tests for the TLS program writer and enforcer variant net (Task 2.8).

All networks are built in pytest's `tmp_path` from the committed fixture with
`build_from_osm`; nothing is written under `data/`. The fixture's junction "1"
is `priority` (Phase 1, Task 1.2), so the traffic-light branch is exercised by
converting it with `set_junction_type` first, exactly as Task 2.8 step 6 says.

Observed fixture geometry (Phase 1, Task 1.5): approach edges 201 = N,
202 = E, 203 = S, 204 = W, one lane each. A traffic light therefore controls
4 approaches x 3 movements (L/T/R) = 12 links, ordered 0-2 (201/N), 3-5
(202/E), 6-8 (203/S), 9-11 (204/W); within an approach netconvert orders the
links right, through, left (so 0 = R, 1 = T, 2 = L for 201).

The smoke test at the end runs `sumo` for 60 s on the written program: the two
defects this writer had (a reused programID and priority left turns) are
invisible in the XML and only SUMO can show them.
"""

from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree

from app import config
from app.demand.flows import build_flows, load_rows_naive
from app.optimize.tls import (
    enforcer_net,
    junction_type,
    read_tls_meta,
    set_junction_type,
    write_program_additional,
)
from app.optimize.webster import webster_two_phase
from app.sim.build_net import build_from_osm
from app.sim.network import junction_approaches, load_net
from app.sim.run import SimRunner
from app.sim.vtypes import write_vtypes

FIXTURE_OSM = Path(__file__).resolve().parent / "fixtures" / "crossing.osm.xml"
DEMAND_CSV = Path(__file__).resolve().parent / "fixtures" / "demand_sample.csv"
JUNCTION_ID = "1"

# Fresh program id the writer must use (never the net's own program id).
FRESH_PROGRAM_ID = "andar_plan"

# netconvert's `<connection dir>` value -> the L/T/R movement it means.
_DIR_TO_TURN = {"l": "L", "s": "T", "r": "R", "t": "T"}

# Task 2.6 worked operator example (same demand as test_webster/test_candidates):
# N=800, S=600, E=400, W=300 PCU/h, one lane each, saturation 1800 PCU/h:
#   y_NS = max(800, 600)/1/1800 = 0.4444
#   y_EW = max(400, 300)/1/1800 = 0.2222 -> Y = 0.6667
#   L = 2 * (3 + 1) = 8 s, operator cycle 180 s -> G = 172 s
#   g_NS = round(172 * 0.4444 / 0.6667) = 115 s, g_EW = 172 - 115 = 57 s
OPERATOR_PCU = {"N": 800, "S": 600, "E": 400, "W": 300}
ONE_LANE_EACH = {"N": 1, "S": 1, "E": 1, "W": 1}


def _build(tmp_path: Path) -> tuple[Path, Path]:
    """Build the fixture once: returns (net path, plain prefix)."""
    net_dir = tmp_path / "net"
    plain_prefix = tmp_path / "plain" / "base"
    return build_from_osm(FIXTURE_OSM, net_dir, plain_prefix), plain_prefix


def _operator_plan():
    return webster_two_phase(
        OPERATOR_PCU, ONE_LANE_EACH, config, fixed_cycle_s=180
    )


def _ns_link_indices(net_path: Path, meta: dict) -> set[int]:
    """Link indices whose from-edge is an N or S approach (geometry, not names)."""
    labels = {
        approach.edge_id: approach.label
        for approach in junction_approaches(load_net(net_path), JUNCTION_ID)
    }
    return {
        index
        for index, edge_id in meta["link_edges"].items()
        if labels[edge_id][0] in ("N", "S")
    }


def _turn_by_link(net_path: Path) -> dict[int, str]:
    """L/T/R per controlled link, read from netconvert's own `dir` attribute.

    Deliberately independent of `turn_pairs` (which the writer uses): the test
    checks the writer's output against the network's own movement description.
    """
    root = ElementTree.parse(net_path).getroot()
    return {
        int(connection.get("linkIndex")): _DIR_TO_TURN[connection.get("dir")]
        for connection in root.findall("connection")
        if connection.get("tl") == JUNCTION_ID
        and connection.get("linkIndex") is not None
        and connection.get("dir") in _DIR_TO_TURN
    }


def test_traffic_light_variant_program_overrides_net(tmp_path: Path) -> None:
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
    # carrying BOTH ends (the turn classification needs the to-edge).
    assert len(meta["link_edges"]) == 12
    assert set(meta["link_edges"]) == set(range(12))
    assert len(meta["link_to_edges"]) == 12
    assert set(meta["link_to_edges"]) == set(range(12))

    ns = _ns_link_indices(tl_net, meta)
    # 201 (N) -> 0-2 and 203 (S) -> 6-8; EW is 202 (E) -> 3-5, 204 (W) -> 9-11.
    assert ns == {0, 1, 2, 6, 7, 8}

    plan = _operator_plan()
    assert plan.cycle_s == 180
    out = write_program_additional(
        tl_net, JUNCTION_ID, plan, tmp_path / "program.add.xml"
    )
    assert Path(out).is_file()

    root = ElementTree.parse(out).getroot()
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
    assert len(phases) == 6
    durations = [float(phase.get("duration")) for phase in phases]
    # [g_NS, yellow, all-red, g_EW, yellow, all-red]
    assert durations == [115, 3, 1, 57, 3, 1]
    assert sum(durations) == plan.cycle_s

    states = [phase.get("state") for phase in phases]
    assert [len(state) for state in states] == [12] * 6
    # Through/right links are `G`; LEFT turns are permissive `g` (assumption C1),
    # so a left yields to the opposing through instead of colliding with it.
    # netconvert orders each approach's links R, T, L (201: 0=R, 1=T, 2=L).
    assert states == [
        "GGgrrrGGgrrr",  # NS green
        "yyyrrryyyrrr",  # NS yellow
        "rrrrrrrrrrrr",  # all-red
        "rrrGGgrrrGGg",  # EW green
        "rrryyyrrryyy",  # EW yellow
        "rrrrrrrrrrrr",  # all-red
    ]
    turns = _turn_by_link(tl_net)
    assert turns == {
        0: "R", 1: "T", 2: "L", 3: "R", 4: "T", 5: "L",
        6: "R", 7: "T", 8: "L", 9: "R", 10: "T", 11: "L",
    }
    # Both streets have a left turn, so the `g` state is really exercised.
    assert any(turns[index] == "L" for index in ns)
    assert any(turns[index] == "L" for index in set(range(12)) - ns)
    for index in ns:
        assert states[0][index] == ("g" if turns[index] == "L" else "G")
        assert states[1][index] == "y"
        assert states[2][index] == "r"
        assert states[3][index] == "r"
    for index in set(range(12)) - ns:
        assert states[0][index] == "r"
        assert states[3][index] == ("g" if turns[index] == "L" else "G")
        assert states[4][index] == "y"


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
    plan = _operator_plan()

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
    out = write_program_additional(
        converted["net_path"], JUNCTION_ID, plan, tmp_path / "enforcer.add.xml"
    )
    written = ElementTree.parse(out).getroot().find("tlLogic")
    assert written is not None
    # Fresh program id, so loading this file adds a program instead of being
    # rejected as a duplicate (Task 2.13 root fix).
    assert written.get("programID") == FRESH_PROGRAM_ID
    assert written.get("programID") != converted["meta"]["program_id"]
    assert len(written.findall("phase")) == 6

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

    Task 2.13 found two writer defects that only a real run exposes:

    * reusing the net's own ``programID`` → SUMO 1.26 exits with
      "Another logic with id '1' and programID '0' exists";
    * giving left turns priority ``G`` against the opposing through ``G`` →
      junction collisions (``--collision.check-junctions``).

    Both were invisible to the earlier XML-only tests, so this test is mandatory
    (Task 2.8 step 6(a), corrected).
    """
    net_path, plain_prefix = _build(tmp_path)
    tl_net = set_junction_type(
        plain_prefix, JUNCTION_ID, "traffic_light", tmp_path / "tl"
    )
    program = write_program_additional(
        tl_net, JUNCTION_ID, _operator_plan(), tmp_path / "program.add.xml"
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
        additional_paths=[vtypes_path, program],
        out_dir=tmp_path / "run",
        seed=3,
        begin_s=0,
        end_s=60,
    )

    assert output.returncode == 0
    assert "Another logic" not in output.stderr_tail, output.stderr_tail
    # SUMO rejects a `G` left against the opposing through at load time:
    # "Unsafe green phase … Lane … is targeted by 2 'G'-links. (use 'g' instead)".
    # That warning appears even in a 60 s run (measured: the old all-`G` program
    # raised it immediately and collided from t≈1445 s), so this assertion is the
    # 60 s stand-in for the longer collision check.
    assert "Unsafe green phase" not in output.stderr_tail, output.stderr_tail
    # AGENTS.md §13: no teleport, and left turns must not collide with the
    # opposing through they now yield to.
    assert output.teleports == 0, output.stderr_tail
    assert output.collisions == 0, output.stderr_tail
