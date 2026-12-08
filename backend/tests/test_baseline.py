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

import pytest

from app import config
from app.optimize.baseline import (
    BEFORE_LABEL,
    CANDIDATE_LABEL,
    ENFORCER_LABEL,
    Baseline,
    Scenario,
    baseline_from_request,
    baseline_scenario,
    before_scenario,
    candidate_scenario,
    check_entered_greens,
    imported_program_summary,
)
from app.optimize.phases import default_phases
from app.optimize.tls import PLAN_PROGRAM_ID, junction_type, set_junction_type
from app.optimize.webster import webster_two_phase
from app.sim.build_net import build_from_osm
from app.sim.network import load_net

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


# --------------------------------------------------------------------------
# Explicit comparison baseline ("Compared with: …")
# --------------------------------------------------------------------------

UNREGULATED_DESCRIPTION = "unregulated junction (no signal or officer)"


def _tl_net(tmp_path: Path) -> tuple[Path, Path]:
    """The fixture rebuilt as a signalized junction: ``(net, plain_prefix)``."""
    _, plain_prefix = _build(tmp_path)
    tl_net = set_junction_type(
        plain_prefix, JUNCTION_ID, "traffic_light", tmp_path / "tl"
    )
    return tl_net, plain_prefix


def test_default_baseline_is_unregulated_even_at_a_signalized_junction(
    tmp_path: Path,
) -> None:
    """A mapped signal is still compared with "no signal or officer"."""
    tl_net, plain_prefix = _tl_net(tmp_path)
    assert junction_type(tl_net, JUNCTION_ID) == "traffic_light"
    phase_plan = default_phases(load_net(tl_net), JUNCTION_ID)

    scenario, info = baseline_scenario(
        tl_net,
        plain_prefix,
        JUNCTION_ID,
        Baseline(),
        phase_plan,
        tmp_path / "base",
    )

    # The scenario runs on a rebuilt priority VARIANT net, not the mapped signal.
    assert scenario.label == BEFORE_LABEL
    assert scenario.net_path == tmp_path / "base" / "unregulated" / "net.net.xml"
    assert junction_type(scenario.net_path, JUNCTION_ID) == "priority"
    assert scenario.additional_paths == []
    # The original signalized net is untouched.
    assert junction_type(tl_net, JUNCTION_ID) == "traffic_light"

    assert info.mode == "unregulated"
    assert info.description == UNREGULATED_DESCRIPTION
    assert info.cycle_s is None
    assert info.as_dict() == {
        "mode": "unregulated",
        "description": UNREGULATED_DESCRIPTION,
        "cycle_s": None,
        "phases": [],
    }


def test_imported_baseline_keeps_the_signal_program(tmp_path: Path) -> None:
    tl_net, plain_prefix = _tl_net(tmp_path)
    phase_plan = default_phases(load_net(tl_net), JUNCTION_ID)
    cycle_s, phase_count = imported_program_summary(tl_net, JUNCTION_ID)

    scenario, info = baseline_scenario(
        tl_net,
        plain_prefix,
        JUNCTION_ID,
        baseline_from_request("imported"),
        phase_plan,
        tmp_path / "base",
    )

    assert scenario.net_path == tl_net
    assert junction_type(scenario.net_path, JUNCTION_ID) == "traffic_light"
    assert scenario.additional_paths == []
    assert info.mode == "imported"
    assert info.cycle_s == cycle_s
    assert info.description == (
        f"signal program imported with the map (cycle {cycle_s} s, "
        f"{phase_count} phase(s))"
    )
    assert info.phases == ()


def test_imported_baseline_at_a_priority_junction_says_so(tmp_path: Path) -> None:
    net_path, plain_prefix = _build(tmp_path)
    phase_plan = default_phases(load_net(net_path), JUNCTION_ID)

    scenario, info = baseline_scenario(
        net_path,
        plain_prefix,
        JUNCTION_ID,
        Baseline(mode="imported"),
        phase_plan,
        tmp_path / "base",
    )

    assert scenario.net_path == net_path
    assert info.description == (
        "junction as imported with the map (no signal or officer)"
    )
    assert info.cycle_s is None


def test_entered_baseline_writes_the_operator_greens(tmp_path: Path) -> None:
    tl_net, plain_prefix = _tl_net(tmp_path)
    phase_plan = default_phases(load_net(tl_net), JUNCTION_ID)
    assert [phase.name for phase in phase_plan.phases] == [
        "Northbound",
        "Eastbound",
        "Southbound",
        "Westbound",
    ]
    greens = (40, 30, 20, 15)

    scenario, info = baseline_scenario(
        tl_net,
        plain_prefix,
        JUNCTION_ID,
        Baseline(mode="entered", greens=greens),
        phase_plan,
        tmp_path / "base",
    )

    # The imported signal is reused; the entered plan is an added program.
    assert scenario.net_path == tl_net
    assert len(scenario.additional_paths) == 1
    additional = scenario.additional_paths[0]
    assert additional.is_file()
    # Each green followed by the plan's own clearance (3 s yellow, 1 s all-red).
    assert _program_durations(additional) == [
        40, 3, 1, 30, 3, 1, 20, 3, 1, 15, 3, 1,
    ]
    # cycle = sum(greens) + K * (yellow + all-red) = 105 + 4 * 4 = 121 s.
    assert info.cycle_s == 121
    assert info.description == (
        "your entered current plan (cycle 121 s — Northbound 40 s, "
        "Eastbound 30 s, Southbound 20 s, Westbound 15 s)"
    )
    assert info.as_dict()["phases"] == [
        {"name": "Northbound", "green_s": 40},
        {"name": "Eastbound", "green_s": 30},
        {"name": "Southbound", "green_s": 20},
        {"name": "Westbound", "green_s": 15},
    ]


def test_entered_baseline_needs_one_green_per_phase(tmp_path: Path) -> None:
    tl_net, plain_prefix = _tl_net(tmp_path)
    phase_plan = default_phases(load_net(tl_net), JUNCTION_ID)
    assert len(phase_plan.phases) == 4

    with pytest.raises(ValueError, match="needs 4 green durations"):
        check_entered_greens(Baseline(mode="entered", greens=(30, 20)), 4)
    with pytest.raises(ValueError, match="must be 1-120 s"):
        check_entered_greens(Baseline(mode="entered", greens=(40, 30, 20, 0)), 4)
    with pytest.raises(ValueError, match="must be 1-120 s"):
        check_entered_greens(Baseline(mode="entered", greens=(40, 30, 20, 121)), 4)

    # The message is plain and names the phase the operator must fix.
    with pytest.raises(ValueError) as error:
        baseline_scenario(
            tl_net,
            plain_prefix,
            JUNCTION_ID,
            Baseline(mode="entered", greens=(40, 30)),
            phase_plan,
            tmp_path / "base",
        )
    assert "needs 4 green durations (one per phase), got 2" in str(error.value)


def test_baseline_from_request_defaults_and_refuses_bad_input() -> None:
    assert baseline_from_request(None) == Baseline()
    assert baseline_from_request(None).mode == "unregulated"
    assert baseline_from_request("imported") == Baseline(mode="imported")
    assert baseline_from_request("entered", [40, 30]) == Baseline(
        mode="entered", greens=(40, 30)
    )

    with pytest.raises(ValueError, match="unknown baseline mode"):
        baseline_from_request("guess")
    with pytest.raises(ValueError, match="only used with mode 'entered'"):
        baseline_from_request("imported", [30])
    with pytest.raises(ValueError, match="none were given"):
        baseline_from_request("entered", [])
