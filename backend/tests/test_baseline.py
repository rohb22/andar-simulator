"""Tests for the before/candidate scenarios (Task 2.9).

Every network is built in pytest's `tmp_path` from the committed fixture with
`build_from_osm`; nothing is written under `data/`. The fixture's junction "1"
is `priority` (Phase 1, Task 1.2), so:

* the unsignalized branch is the fixture itself;
* the signalized branch is produced by forcing the junction to `traffic_light`
  with `set_junction_type` first, exactly as Task 2.9 step 3 says.

The plan is the Task 2.6 operator example (180 s cycle, NS 115 s / EW 57 s), so
the written program's durations are easy to assert.
"""

from pathlib import Path
from xml.etree import ElementTree

from app import config
from app.optimize.baseline import (
    BEFORE_LABEL,
    CANDIDATE_LABEL,
    ENFORCER_LABEL,
    Scenario,
    before_scenario,
    candidate_scenario,
)
from app.optimize.tls import PLAN_PROGRAM_ID, junction_type, set_junction_type
from app.optimize.webster import webster_two_phase
from app.sim.build_net import build_from_osm

FIXTURE_OSM = Path(__file__).resolve().parent / "fixtures" / "crossing.osm.xml"
JUNCTION_ID = "1"

# Task 2.6 worked operator example (see test_webster/test_tls): N=800, S=600,
# E=400, W=300 PCU/h, one lane each, saturation 1800 PCU/h -> Y = 0.6667,
# L = 2 * (3 + 1) = 8 s, G = 172 s -> g_NS = 115 s, g_EW = 57 s.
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


def _program_durations(additional_path: Path) -> list[float]:
    """Durations of the 6 written phases, in order."""
    phases = ElementTree.parse(additional_path).getroot().find("tlLogic").findall(
        "phase"
    )
    return [float(phase.get("duration")) for phase in phases]


def test_before_scenario_uses_the_net_as_imported(tmp_path: Path) -> None:
    net_path, _ = _build(tmp_path)

    scenario = before_scenario(net_path, JUNCTION_ID)

    assert isinstance(scenario, Scenario)
    # The fixture is priority: "before" is the same net, with no TLS at all and
    # no additional file (nothing overrides anything).
    assert scenario.net_path == net_path
    assert scenario.additional_paths == []
    assert scenario.label == BEFORE_LABEL
    assert junction_type(scenario.net_path, JUNCTION_ID) == "priority"


def test_candidate_scenario_converts_an_unsignalized_junction(tmp_path: Path) -> None:
    net_path, plain_prefix = _build(tmp_path)

    scenario = candidate_scenario(
        net_path, plain_prefix, JUNCTION_ID, _operator_plan(), tmp_path / "work"
    )

    # The enforcer branch runs on a rebuilt traffic-light VARIANT net…
    assert scenario.label == ENFORCER_LABEL
    assert scenario.net_path != net_path
    assert scenario.net_path == tmp_path / "work" / "net.net.xml"
    assert junction_type(scenario.net_path, JUNCTION_ID) == "traffic_light"
    # …with exactly one additional file, the program override, in the workdir.
    assert len(scenario.additional_paths) == 1
    additional = scenario.additional_paths[0]
    assert additional.parent == tmp_path / "work"
    assert additional.is_file()
    # [g_NS, yellow, all-red, g_EW, yellow, all-red] from the same plan.
    assert _program_durations(additional) == [115, 3, 1, 57, 3, 1]
    # The base network is untouched: "before" still means an unregulated
    # priority junction.
    assert junction_type(net_path, JUNCTION_ID) == "priority"


def test_signalized_branch_overrides_the_imported_program(tmp_path: Path) -> None:
    net_path, plain_prefix = _build(tmp_path)
    # Force the signalized branch: an imported traffic light with netconvert's
    # default program (programID "0", 12 controlled links).
    tl_net = set_junction_type(
        plain_prefix, JUNCTION_ID, "traffic_light", tmp_path / "tl"
    )
    assert junction_type(tl_net, JUNCTION_ID) == "traffic_light"

    # "Before" is still the net as imported — its existing program, no override.
    before = before_scenario(tl_net, JUNCTION_ID)
    assert before.net_path == tl_net
    assert before.additional_paths == []
    assert before.label == BEFORE_LABEL

    # The candidate reuses the SAME net (no variant rebuild) and only adds the
    # program override.
    plan = _operator_plan()
    scenario = candidate_scenario(
        tl_net, plain_prefix, JUNCTION_ID, plan, tmp_path / "work"
    )
    assert scenario.label == CANDIDATE_LABEL
    assert scenario.net_path == tl_net
    assert len(scenario.additional_paths) == 1
    additional = scenario.additional_paths[0]
    assert additional.is_file()
    assert additional != tl_net
    logic = ElementTree.parse(additional).getroot().find("tlLogic")
    # Same junction id, but a FRESH program id: SUMO 1.26 rejects a program that
    # reuses the net's own (id, programID) pair and activates the last loaded one.
    assert logic.get("id") == JUNCTION_ID
    assert logic.get("programID") != "0"
    assert logic.get("programID") == PLAN_PROGRAM_ID
    assert _program_durations(additional) == [115, 3, 1, 57, 3, 1]
    assert sum(_program_durations(additional)) == plan.cycle_s
