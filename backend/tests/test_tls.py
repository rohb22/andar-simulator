"""Tests for the TLS program writer and enforcer variant net (Task 2.8).

All networks are built in pytest's `tmp_path` from the committed fixture with
`build_from_osm`; nothing is written under `data/`. The fixture's junction "1"
is `priority` (Phase 1, Task 1.2), so the traffic-light branch is exercised by
converting it with `set_junction_type` first, exactly as Task 2.8 step 6 says.

Observed fixture geometry (Phase 1, Task 1.5): approach edges 201 = N,
202 = E, 203 = S, 204 = W, one lane each. A traffic light therefore controls
4 approaches x 3 movements (L/T/R) = 12 links, ordered 0-2 (201/N), 3-5
(202/E), 6-8 (203/S), 9-11 (204/W).
"""

from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree

from app import config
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

FIXTURE_OSM = Path(__file__).resolve().parent / "fixtures" / "crossing.osm.xml"
JUNCTION_ID = "1"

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


def test_traffic_light_variant_program_overrides_net(tmp_path: Path) -> None:
    net_path, plain_prefix = _build(tmp_path)

    # The base net is unsignalized: no program, no controlled links.
    base_meta = read_tls_meta(net_path, JUNCTION_ID)
    assert junction_type(net_path, JUNCTION_ID) == "priority"
    assert base_meta["tl_id"] is None
    assert base_meta["program_id"] is None
    assert base_meta["link_edges"] == {}

    # Step 6(a): convert to a traffic light; netconvert creates a default program.
    tl_net = set_junction_type(
        plain_prefix, JUNCTION_ID, "traffic_light", tmp_path / "tl"
    )
    assert junction_type(tl_net, JUNCTION_ID) == "traffic_light"

    meta = read_tls_meta(tl_net, JUNCTION_ID)
    assert meta["junction_type"] == "traffic_light"
    assert meta["tl_id"] == "1"
    assert meta["program_id"] == "0"  # netconvert's default program id
    # 4 approaches x 3 movements (L/T/R) x 1 lane = 12 controlled links.
    assert len(meta["link_edges"]) == 12
    assert set(meta["link_edges"]) == set(range(12))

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
    # Same junction id and program id as the net: this overrides the loaded
    # program, so no program switching is needed.
    assert logic.get("id") == meta["tl_id"] == "1"
    assert logic.get("programID") == meta["program_id"] == "0"
    assert logic.get("type") == "static"

    phases = logic.findall("phase")
    assert len(phases) == 6
    durations = [float(phase.get("duration")) for phase in phases]
    # [g_NS, yellow, all-red, g_EW, yellow, all-red]
    assert durations == [115, 3, 1, 57, 3, 1]
    assert sum(durations) == plan.cycle_s

    states = [phase.get("state") for phase in phases]
    assert [len(state) for state in states] == [12] * 6
    # Uppercase G on all NS links (including left turns), r everywhere else.
    assert states == [
        "GGGrrrGGGrrr",  # NS green
        "yyyrrryyyrrr",  # NS yellow
        "rrrrrrrrrrrr",  # all-red
        "rrrGGGrrrGGG",  # EW green
        "rrryyyrrryyy",  # EW yellow
        "rrrrrrrrrrrr",  # all-red
    ]
    for index in ns:
        assert states[0][index] == "G"
        assert states[1][index] == "y"
        assert states[2][index] == "r"
        assert states[3][index] == "r"
    for index in set(range(12)) - ns:
        assert states[0][index] == "r"
        assert states[3][index] == "G"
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
    assert written.get("programID") == converted["meta"]["program_id"]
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
