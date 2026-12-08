"""Tests for the per-period optimizer orchestration (Task 2.13).

No SUMO here: `optimize_period` takes an injected runner (the Task 2.10
contract), so every score is arithmetic on canned metrics. Networks are built in
pytest's `tmp_path` from the committed fixture, and the optimizer's own workdir
sits next to that net, so nothing is written under `data/`.

The fake runner is deliberately plan-dependent: it reads the NS green/cycle back
from the signal program the scenario was given and scores the plan from it. That
makes "picks the lowest mean score" a real assertion — the chosen plan is not
just the first or the last candidate in the list.

Canned arithmetic (weights ``{1, 1, 0.05}``):

    score = 1*avg_delay_s + 1*avg_queue_veh - 0.05*throughput_vph
          = (|cycle - 55| + 10) + 1.0 - 25.0
          = |cycle - 55| - 14.0

The AM fixture demand gives a small flow ratio, so Webster's free cycle is
floored to 56 s by the default 10 s hold (4 phases × (10 + 4) s) and the
candidate cycles are ``56, 66, 76``: the 66 s candidates therefore win, proving
the pick is a comparison rather than a position. The fixture's junction has
four approaches, so the phase plan is the four single-approach phases N, E, S,
W (addendum P.1/P.4), and every planned phase carries that approach's real
movements.

The observed/simulated counts are chosen so the GEH check is exercised for real:
the AM rows cover one hour (3600 s) and the eval window is 1800 s, so observed
counts are halved before comparison; the fake simulated counts are exactly that
half, so every pair has GEH 0 and the report is ``matches``.
"""

import re
import shutil
from dataclasses import replace
from pathlib import Path
from xml.etree import ElementTree

import pytest

from app import config
from app.demand.csv_parse import CountsRow
from app.demand.expand import Assumption
from app.optimize.baseline import Baseline
from app.optimize.optimizer import optimize_period
from app.optimize.phases import (
    Phase,
    default_phases,
    phases_path,
    save_phases,
)
from app.optimize.verdict import KEEP_CURRENT_TEXT
from app.optimize.tls import junction_type, set_junction_type
from app.plans.generate import plans_payload
from app.sim.build_net import PLAIN_SUFFIXES, build_from_osm
from app.sim.curation import (
    EdgeCuration,
    Intersection,
    default_intersection,
    intersection_path,
    movements as curated_movements,
    save_intersection,
)
from app.sim.network import load_net

FIXTURE_OSM = Path(__file__).resolve().parent / "fixtures" / "crossing.osm.xml"
JUNCTION_ID = "1"

PERIOD_BY_ID = {period[0]: period for period in config.PERIODS}
AM_PERIOD = PERIOD_BY_ID["am_peak"]
MIDDAY_PERIOD = PERIOD_BY_ID["midday"]

# Windows in seconds (07:00-08:00 and 17:00-18:00).
_AM_WINDOW = (7 * 3600, 8 * 3600)
_PM_WINDOW = (17 * 3600, 18 * 3600)

# The cycle the fake runner likes best; it is one of the candidate cycles of a
# 56 s Webster plan but is NOT the base plan (which is 56 s).
BEST_CYCLE_S = 66


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """Build the fixture network once: ``(net_path, plain_prefix)``."""
    root = tmp_path_factory.mktemp("optimizer_net")
    net_path = build_from_osm(FIXTURE_OSM, root / "net", root / "plain" / "base")
    return net_path, root / "plain" / "base"


def _movements(window: tuple[int, int], scale: int = 1) -> list[CountsRow]:
    """A small full-format period: three turns per approach, one class."""
    rows: list[CountsRow] = []
    for approach, through in (("N", 150), ("E", 100), ("S", 100), ("W", 100)):
        for turn, count in (("T", through), ("L", 20), ("R", 20)):
            rows.append(
                CountsRow(
                    None,
                    approach,
                    turn,
                    window[0],
                    window[1],
                    "car",
                    count * scale,
                )
            )
    return rows


def _program_durations(additional_path: Path) -> list[float]:
    """Every written phase duration, in order (greens, yellow, all-red)."""
    phases = (
        ElementTree.parse(additional_path).getroot().find("tlLogic").findall("phase")
    )
    return [float(phase.get("duration")) for phase in phases]


def _program_cycle(additional_paths) -> int | None:
    """Cycle length of the written signal program, or None for the before run."""
    program = next(
        (
            Path(path)
            for path in additional_paths
            if str(path).endswith("_program.add.xml")
        ),
        None,
    )
    if program is None:
        return None
    phases = (
        ElementTree.parse(program).getroot().find("tlLogic").findall("phase")
    )
    return int(round(sum(float(phase.get("duration")) for phase in phases)))


def _sim_pairs(rows: list[CountsRow]) -> dict:
    """Simulated movement counts that exactly match the rescaled observed ones."""
    totals: dict[tuple[str, str], int] = {}
    for row in rows:
        key = (row.approach, row.turn)
        totals[key] = totals.get(key, 0) + row.count
    # eval_s / covered_seconds = 1800 / 3600 = 0.5 for the one-hour fixture bins.
    return {key: round(total * 0.5) for key, total in totals.items()}


class FakeRunner:
    """Injected runner: plan-dependent canned metrics, no SUMO.

    The score is ``|cycle - best_cycle|`` plus a constant, so the optimizer can
    only reach the right answer by comparing the candidates it evaluated.
    """

    def __init__(self, sim_pairs: dict, best_cycle: int = BEST_CYCLE_S):
        self.sim_pairs = sim_pairs
        self.best_cycle = best_cycle
        self.calls: list[dict] = []

    def __call__(
        self, net_path, routes_path, additional_paths, out_dir, seed, end_s
    ) -> dict:
        cycle = _program_cycle([Path(path) for path in additional_paths])
        self.calls.append(
            {
                "net_path": Path(net_path),
                "additional_paths": [Path(path) for path in additional_paths],
                "seed": seed,
                "cycle": cycle,
            }
        )
        # No program means the before scenario: the worst possible number.
        delay = 90.0 if cycle is None else float(abs(cycle - self.best_cycle) + 10)
        return {
            "avg_delay_s": delay,
            "avg_queue_veh": 1.0,
            "throughput_vph": 500.0,
            "max_queue_veh": 2.0,
            "inserted": 300,
            "completed": 250,
            "teleports": 0,
            "collisions": 0,
            "sim_pairs": dict(self.sim_pairs),
        }


def _optimize(
    built: tuple[Path, Path],
    period: tuple,
    rows: list[CountsRow],
    runner: FakeRunner,
    **kwargs,
) -> dict:
    net_path, plain_prefix = built
    return optimize_period(
        net_path,
        plain_prefix,
        JUNCTION_ID,
        rows,
        period,
        config,
        None,  # no cache: every seed really calls the runner
        runner=runner,
        **kwargs,
    )


def test_optimize_period_picks_the_lowest_score_candidate(
    built: tuple[Path, Path],
) -> None:
    rows = _movements(_AM_WINDOW)
    runner = FakeRunner(_sim_pairs(rows))

    result = _optimize(built, AM_PERIOD, rows, runner)

    assert result["status"] == "complete"
    assert result["period_id"] == "am_peak"
    assert result["window"] == "07:00-09:00"
    # The committed fixture is an unsignalized (priority) junction, so the
    # candidates were simulated on the converted traffic-light variant and every
    # one of them is an enforcer run — not a "candidate" of an existing signal.
    assert result["before"]["label"] == "before"
    assert result["after"]["label"] == "enforcer"

    # Every seed was evaluated for the before scenario and for each candidate.
    assert len(runner.calls) > len(config.SEEDS)
    assert [call["seed"] for call in runner.calls[: len(config.SEEDS)]] == list(
        config.SEEDS
    )

    # The best candidate is the one the fake runner likes, not the base plan:
    # Webster's cycle is floored to 56 s by the 10 s hold; 66 s is a neighbour.
    chosen = result["plan"]
    assert chosen.cycle_s == BEST_CYCLE_S
    assert result["cycle_source"] == chosen.cycle_source == "webster"
    assert result["candidates_top10"][0]["plan"].cycle_s == BEST_CYCLE_S
    assert (
        result["candidates_top10"][0]["score_mean"] == result["after"]["score_mean"]
    )

    # The optimizer used the default single-approach plan: one phase per
    # approach, named and ordered N, E, S, W (addendum P.1/P.4).
    assert [phase["name"] for phase in result["phases"]] == [
        "Northbound",
        "Eastbound",
        "Southbound",
        "Westbound",
    ]
    assert [phase.name for phase in chosen.phases] == [
        "Northbound",
        "Eastbound",
        "Southbound",
        "Westbound",
    ]
    # Each phase carries exactly its own approach's real movements, in the same
    # order as the phase plan, so the TLS writer greens the stored movements
    # instead of writing an all-red program.
    assert [phase.movements for phase in chosen.phases] == [
        phase["movements"] for phase in result["phases"]
    ]
    edge_by_name = {
        "Northbound": "201",
        "Eastbound": "202",
        "Southbound": "203",
        "Westbound": "204",
    }
    for phase in result["phases"]:
        assert phase["movements"]
        assert {movement[0] for movement in phase["movements"]} == {
            edge_by_name[phase["name"]]
        }

    # The pick is the minimum: sorting the reported candidates ascending and
    # taking the first agrees with `after`, and no candidate is better than it.
    reported = [entry["score_mean"] for entry in result["candidates_top10"]]
    assert reported == sorted(reported)
    assert result["after"]["score_mean"] == min(reported)
    assert result["candidates_evaluated"] >= len(result["candidates_top10"])
    assert len(result["candidates_top10"]) <= 10

    # before (no program, delay 90) vs after (|66 - 66| + 10 = 10):
    #   before score = 90 + 1 - 25 = 66
    #   after  score = 10 + 1 - 25 = -14
    assert result["before"]["score_mean"] == pytest.approx(66.0)
    assert result["after"]["score_mean"] == pytest.approx(-14.0)
    assert result["after"]["score_mean"] < result["before"]["score_mean"]
    assert "warning" not in result

    # The chosen neighbour is above the 56 s floor the default 10 s hold sets,
    # so no bound shaped it: the result says so instead of claiming a clamp.
    assert result["constraints"] == {
        "min_hold_s": config.MIN_HOLD_S,
        "max_cycle_s": config.MAX_CYCLE_S,
        "fixed_cycle_s": None,
        "binding": [],
    }
    plan = plans_payload([result], "Fixture crossing")["plans"][0]
    assert "  Why: Short cycles keep delay low at this traffic volume." in plan["text"]
    # The verdict is carried with the numbers and closes the printed plan.
    assert result["recommendation"]["kind"] == "apply_rotation"
    assert result["recommendation"]["text"] == (
        "Use this rotation. Expected average delay: 90 -> 10 seconds "
        "(simulated)."
    )
    assert plan["recommendation"] == result["recommendation"]
    assert plan["text"].splitlines()[-1] == (
        f"Recommendation: {result['recommendation']['text']}"
    )

    # The objective, the basis and the seeds are stored with the numbers.
    assert result["weights"] == config.SCORE_WEIGHTS
    assert result["seeds"] == list(config.SEEDS)
    assert result["demand_basis"] == "observed (full)"
    assert result["assumptions"] == []

    # GEH at the data's own granularity: full format -> turn level, and the
    # canned simulated counts match the rescaled observed ones exactly.
    assert result["validation"]["level"] == "turn"
    assert result["validation"]["status"] == "matches"
    assert result["validation"]["pct_under_5"] == 100.0
    # Simulated counts are averaged across the seeds (identical here).
    assert result["after"]["sim_pairs_mean"][("N", "T")] == 75

    # No SUMO ran, so no cache was consulted.
    assert result["cache_hits"] == 0
    assert result["wall_time_s"] >= 0.0


def test_keep_current_verdict_when_no_candidate_beats_the_before(
    built: tuple[Path, Path],
) -> None:
    """A rotation that does not beat the current control says so plainly.

    The fake runner is pushed so far from every candidate cycle that every
    candidate scores worse than the unsignalized before run. The plan and its
    numbers are still returned; only the verdict says not to use it.
    """
    rows = _movements(_AM_WINDOW)
    runner = FakeRunner(_sim_pairs(rows), best_cycle=-500)

    result = _optimize(built, AM_PERIOD, rows, runner)

    assert result["status"] == "complete"
    assert result["after"]["score_mean"] >= result["before"]["score_mean"]
    assert result["plan"].cycle_s > 0
    assert result["recommendation"] == {
        "kind": "keep_current",
        "text": KEEP_CURRENT_TEXT,
    }
    plan = plans_payload([result], "Fixture crossing")["plans"][0]
    assert plan["recommendation"] == result["recommendation"]
    assert plan["text"].splitlines()[-1] == f"Recommendation: {KEEP_CURRENT_TEXT}"


def test_not_feasible_verdict_names_each_arms_flow_ratio(tmp_path: Path) -> None:
    """Sathon-style refusal: no single-approach plan at these volumes.

    This is the real fixture network with heavy fake rows (760 vehicles/hour
    on every arm, so total Y is well above 1.0 at the 240 s maximum cycle) and
    the optimizer never simulates a candidate. The verdict must carry the
    per-arm ratios a person can act on, not just a bare 'saturated'.
    """
    plain_prefix = tmp_path / "plain" / "base"
    net_path = build_from_osm(FIXTURE_OSM, tmp_path / "net", plain_prefix)
    net = load_net(net_path)
    names = ["Surasak Road", "Sathon Road", "Silom Road", "Rama IV Road"]
    default = default_phases(net, JUNCTION_ID)
    save_phases(
        phases_path(tmp_path),
        [
            Phase(id=phase.id, name=name, movements=phase.movements)
            for phase, name in zip(default.phases, names)
        ],
    )

    rows = _movements(_AM_WINDOW, scale=4)
    result = _optimize((net_path, plain_prefix), AM_PERIOD, rows, FakeRunner({}))

    assert result["status"] == "saturated"
    recommendation = result["recommendation"]
    assert recommendation["kind"] == "not_feasible"
    assert result["message"] == recommendation["text"]
    # Total Y plus every arm's own ratio with 2 decimals, busiest first.
    text = recommendation["text"]
    assert re.search(r"total Y = \d+\.\d{2}", text) is not None
    for name in names:
        assert re.search(rf"{re.escape(name)} \d\.\d{{2}}(,|\))", text) is not None
    assert text.index("Surasak Road") < text.index("Sathon Road")
    assert "Options: add a lane on Surasak Road, divert some traffic, or keep " in text
    # No plan is invented for demand the phase plan cannot serve.
    assert "plan" not in result


def test_stored_phase_plan_is_the_plan_that_is_split_and_greened(
    tmp_path: Path,
) -> None:
    """A stored ``net/phases.json`` replaces the default plan: names, order, K.

    Two phases (N, E) instead of the four-approach default: the split must have
    K = 2 (8 s of clearance, not 16), the phase names must be the stored ones,
    and the approaches left out are reported as never green rather than
    silently given a phase.
    """
    plain_prefix = tmp_path / "plain" / "base"
    net_path = build_from_osm(FIXTURE_OSM, tmp_path / "net", plain_prefix)
    save_phases(
        phases_path(tmp_path),
        [
            Phase(
                id="p1",
                name="North leg",
                movements=(("201", "-202"), ("201", "-203"), ("201", "-204")),
            ),
            Phase(
                id="p2",
                name="East leg",
                movements=(("202", "-203"), ("202", "-204"), ("202", "-201")),
            ),
        ],
    )

    rows = _movements(_AM_WINDOW)
    runner = FakeRunner(_sim_pairs(rows))
    result = _optimize((net_path, plain_prefix), AM_PERIOD, rows, runner)

    assert result["status"] == "complete"
    assert [phase["name"] for phase in result["phases"]] == ["North leg", "East leg"]
    assert [phase.name for phase in result["plan"].phases] == [
        "North leg",
        "East leg",
    ]
    assert [phase.movements for phase in result["plan"].phases] == [
        [["201", "-202"], ["201", "-203"], ["201", "-204"]],
        [["202", "-203"], ["202", "-204"], ["202", "-201"]],
    ]
    # K = 2 phases: 2 * (3 + 1) = 8 s of clearance per cycle.
    assert sum(phase.green_s for phase in result["plan"].phases) + 8 == (
        result["plan"].cycle_s
    )
    notes = " ".join(result.get("notes", []))
    assert "203" in notes and "never gets green" in notes
    assert "204" in notes and "never gets green" in notes


def test_signalized_junction_candidates_keep_the_candidate_label(
    tmp_path: Path,
) -> None:
    """A junction that already has a signal is NOT relabelled as an enforcer.

    The counterpart of the assertion above: the label is decided from the
    original net, so a real traffic light's candidates stay ``"candidate"`` and
    plan text keeps the controller wording (Task 2.14).
    """
    plain_prefix = tmp_path / "plain" / "base"
    build_from_osm(FIXTURE_OSM, tmp_path / "net", plain_prefix)
    # The fixture imports as priority, so force the signalized case.
    tl_net = set_junction_type(
        plain_prefix, JUNCTION_ID, "traffic_light", tmp_path / "tl"
    )
    assert junction_type(tl_net, JUNCTION_ID) == "traffic_light"

    rows = _movements(_AM_WINDOW)
    runner = FakeRunner(_sim_pairs(rows))
    result = optimize_period(
        tl_net,
        plain_prefix,
        JUNCTION_ID,
        rows,
        AM_PERIOD,
        config,
        None,
        runner=runner,
    )

    assert result["status"] == "complete"
    assert result["after"]["label"] == "candidate"
    # The candidates all run on the imported signal net itself: no enforcer
    # variant for them. The BEFORE run is the explicit default baseline
    # (unregulated), so it runs on a rebuilt priority variant instead.
    candidate_calls = runner.calls[len(config.SEEDS) :]
    assert {call["net_path"] for call in candidate_calls} == {tl_net}
    assert result["baseline"]["description"] == (
        "unregulated junction (no signal or officer)"
    )


def test_default_baseline_is_unregulated_and_reported(
    built: tuple[Path, Path],
) -> None:
    rows = _movements(_AM_WINDOW)
    result = _optimize(built, AM_PERIOD, rows, FakeRunner(_sim_pairs(rows)))

    assert result["status"] == "complete"
    assert result["baseline"] == {
        "mode": "unregulated",
        "description": "unregulated junction (no signal or officer)",
        "cycle_s": None,
        "phases": [],
    }


def test_imported_baseline_runs_the_net_as_is(built: tuple[Path, Path]) -> None:
    rows = _movements(_AM_WINDOW)
    runner = FakeRunner(_sim_pairs(rows))

    result = _optimize(
        built,
        AM_PERIOD,
        rows,
        runner,
        baseline=Baseline(mode="imported"),
    )

    assert result["status"] == "complete"
    assert result["baseline"]["mode"] == "imported"
    # The fixture is priority, so the imported baseline has no program at all.
    assert result["baseline"]["description"] == (
        "junction as imported with the map (no signal or officer)"
    )
    assert result["baseline"]["cycle_s"] is None
    # The before run loaded no program (cycle None in the fake runner's view).
    assert runner.calls[0]["cycle"] is None


def test_entered_baseline_writes_the_greens_and_reports_the_cycle(
    built: tuple[Path, Path],
) -> None:
    rows = _movements(_AM_WINDOW)
    runner = FakeRunner(_sim_pairs(rows))
    greens = (10, 10, 10, 10)

    result = _optimize(
        built,
        AM_PERIOD,
        rows,
        runner,
        baseline=Baseline(mode="entered", greens=greens),
    )

    assert result["status"] == "complete"
    # 4 greens * (10 s hold + 4 s clearance) = 56 s.
    assert result["baseline"]["cycle_s"] == 56
    assert result["baseline"]["description"] == (
        "your entered current plan (cycle 56 s — Northbound 10 s, "
        "Eastbound 10 s, Southbound 10 s, Westbound 10 s)"
    )
    assert result["baseline"]["phases"] == [
        {"name": "Northbound", "green_s": 10},
        {"name": "Eastbound", "green_s": 10},
        {"name": "Southbound", "green_s": 10},
        {"name": "Westbound", "green_s": 10},
    ]
    # The before run simulated exactly those greens (one program per phase).
    before_cycle = runner.calls[0]["cycle"]
    assert before_cycle == 56
    programs = [
        path
        for path in runner.calls[0]["additional_paths"]
        if str(path).endswith("_program.add.xml")
    ]
    assert len(programs) == 1
    assert _program_durations(programs[0]) == [
        10, 3, 1, 10, 3, 1, 10, 3, 1, 10, 3, 1,
    ]


def test_no_data_period_is_refused_with_the_agents_message(
    built: tuple[Path, Path],
) -> None:
    runner = FakeRunner({})
    # Only AM rows: midday has no counts at all.
    result = _optimize(built, MIDDAY_PERIOD, _movements(_AM_WINDOW), runner)

    assert result["status"] == "no_data"
    assert result["period_id"] == "midday"
    assert "no counts for period midday" in result["message"]
    assert "AGENTS §7: do not invent demand" in result["message"]
    # Nothing was simulated and no plan was invented for the empty period.
    assert runner.calls == []
    assert "plan" not in result
    assert "validation" not in result


def test_operator_cycle_is_held_fixed_across_every_candidate(
    built: tuple[Path, Path],
) -> None:
    rows = _movements(_PM_WINDOW)
    runner = FakeRunner(_sim_pairs(rows))

    result = _optimize(
        built, PERIOD_BY_ID["pm_peak"], rows, runner, fixed_cycle_s=180
    )

    assert result["status"] == "complete"
    assert result["plan"].cycle_s == 180
    assert result["cycle_source"] == "operator"
    assert result["plan"].cycle_source == "operator"
    # Task 2.7 never varies an operator-set cycle: every candidate keeps 180 s.
    assert all(entry["plan"].cycle_s == 180 for entry in result["candidates_top10"])
    # Every simulated candidate program summed to exactly the operator's cycle.
    assert {call["cycle"] for call in runner.calls if call["cycle"] is not None} == {
        180
    }
    # The four single-approach phases still sum into the operator's cycle:
    # 4 interchanges * (3 s yellow + 1 s all-red) = 16 s of clearance.
    greens = {phase.name: phase.green_s for phase in result["plan"].phases}
    assert sum(greens.values()) + 16 == 180

    # A human fixed the cycle, so the result names that bound and the plan text
    # says it in one sentence (rendered verbatim by the UI).
    assert result["constraints"]["binding"] == ["fixed_cycle"]
    assert result["constraints"]["fixed_cycle_s"] == 180
    text = plans_payload([result], "Fixture crossing")["plans"][0]["text"]
    assert "  Why: Fixed cycle 180 s applied." in text


def test_minimum_hold_shapes_the_plan_and_says_why(
    built: tuple[Path, Path],
) -> None:
    """A 20 s hold raises the 4-phase floor to 96 s and every green holds 20 s.

    The fake runner likes the floor cycle, so the chosen plan *is* the hold
    bound: the result and the plan text must say so, and no candidate may run a
    cycle below K × (hold + clearance).
    """
    rows = _movements(_AM_WINDOW)
    runner = FakeRunner(_sim_pairs(rows), best_cycle=96)

    result = _optimize(built, AM_PERIOD, rows, runner, min_hold_s=20)

    assert result["status"] == "complete"
    chosen = result["plan"]
    # 4 phases * (20 s hold + 4 s clearance) = 96 s.
    assert chosen.cycle_s == 96
    assert all(phase.green_s >= 20 for phase in chosen.phases)
    assert sum(phase.green_s for phase in chosen.phases) + 16 == 96

    assert result["constraints"] == {
        "min_hold_s": 20,
        "max_cycle_s": config.MAX_CYCLE_S,
        "fixed_cycle_s": None,
        "binding": ["min_hold"],
    }
    # No simulated candidate program was shorter than the hold floor.
    assert all(
        call["cycle"] is None or call["cycle"] >= 96 for call in runner.calls
    )

    plan = plans_payload([result], "Fixture crossing")["plans"][0]
    assert "  Why: Minimum hold 20 s applied — the cycle grew to fit it." in (
        plan["text"]
    )
    # The Additive constraints block travels with the plan payload.
    assert plan["constraints"]["binding"] == ["min_hold"]


def test_a_hold_outside_the_operator_range_is_refused(
    built: tuple[Path, Path],
) -> None:
    """Never clamped silently: 6 s and 41 s raise a plain ValueError."""
    rows = _movements(_AM_WINDOW)
    for hold in (6, 41):
        with pytest.raises(ValueError) as excinfo:
            _optimize(
                built, AM_PERIOD, rows, FakeRunner(_sim_pairs(rows)),
                min_hold_s=hold,
            )
        assert "outside the allowed 7-40 s range" in str(excinfo.value)


def test_simple_format_result_carries_the_basis_and_assumptions(
    built: tuple[Path, Path],
) -> None:
    rows = _movements(_AM_WINDOW)
    runner = FakeRunner(_sim_pairs(rows))
    assumptions = [
        Assumption(
            "turn_split",
            "no turn breakdown in data — assumed split",
            editable=True,
            values={"T": 0.7, "R": 0.15, "L": 0.15},
        ),
        Assumption(
            "class_all_car",
            "no class breakdown in data — all counted vehicles simulated as 'car'",
            editable=False,
        ),
    ]

    result = _optimize(
        built,
        AM_PERIOD,
        rows,
        runner,
        demand_format="simple_approach",
        assumptions=assumptions,
    )

    assert result["status"] == "complete"
    assert result["demand_basis"] == "observed totals + assumed splits"
    # Carried verbatim: the same objects, so the UI can show the exact values.
    assert result["assumptions"] == assumptions
    # Granularity follows the upload: simple_approach validates per approach.
    assert result["validation"]["level"] == "approach"
    assert result["validation"]["status"] == "matches"


# --- Curated intersection (addendum C.3) ------------------------------------


def _excluding(document: Intersection, excluded: set[str]) -> Intersection:
    """A copy of a default curation with the given arms marked excluded."""
    return Intersection(
        center_junctions=document.center_junctions,
        edges={
            edge_id: (
                EdgeCuration(name=entry.name, role="excluded")
                if edge_id in excluded
                else entry
            )
            for edge_id, entry in document.edges.items()
        },
        phase_order=document.phase_order,
    )


def test_curated_exclusion_removes_the_arm_from_phases_flows_and_plan(
    tmp_path: Path,
) -> None:
    """Task C.3: keeping 3 of 4 arms simulates exactly those 3.

    The west arm (``204`` entering, ``-204`` exiting) is excluded in the stored
    curation. The optimizer must derive the phase names/order from the curation,
    write flows only on the kept arms, and let no metric, phase or plan line
    mention the excluded edge.
    """
    plain_prefix = tmp_path / "plain" / "base"
    net_path = build_from_osm(FIXTURE_OSM, tmp_path / "net", plain_prefix)
    net = load_net(net_path)
    document = default_intersection(net, center_junctions=JUNCTION_ID)
    curated = _excluding(document, {"204", "-204"})
    save_intersection(intersection_path(tmp_path), curated)

    # Demand only for the movements the curated intersection still has: removing
    # the west arm also removes the turns into/out of it (E's through, N's
    # right), which is exactly what the curation means.
    label_by_edge = {"201": "N", "202": "E", "203": "S"}
    rows = [
        CountsRow(None, label_by_edge[movement.from_edge_id], movement.turn,
                  _AM_WINDOW[0], _AM_WINDOW[1], "car", 100)
        for movement in curated_movements(curated, net)
    ]
    runner = FakeRunner(_sim_pairs(rows))
    result = _optimize((net_path, plain_prefix), AM_PERIOD, rows, runner)

    assert result["status"] == "complete"
    # 3 of the 4 default phases survive, with the curation-derived names/order.
    assert [phase["name"] for phase in result["phases"]] == [
        "Northbound",
        "Eastbound",
        "Southbound",
    ]
    assert [phase.name for phase in result["plan"].phases] == [
        "Northbound",
        "Eastbound",
        "Southbound",
    ]

    kept_edges = {"201", "202", "203", "-201", "-202", "-203"}
    for phase in result["phases"]:
        assert phase["movements"]
        for from_edge, to_edge in phase["movements"]:
            assert from_edge in kept_edges, phase
            assert to_edge in kept_edges, phase

    # Flows: one per counted kept movement, none touching the excluded edge.
    flows = (
        Path(net_path).parent / "optimize" / "am_peak" / "flows.rou.xml"
    ).read_text(encoding="utf-8")
    assert "204" not in flows
    assert flows.count("<flow ") == len(rows)

    # Metrics and plan text: the simulated counts are the kept movements only,
    # and the plan names exactly the three kept phases.
    assert set(approach for approach, _turn in result["after"]["sim_pairs_mean"]) == {
        "N",
        "E",
        "S",
    }
    plan_text = plans_payload([result], "Curated")["plans"][0]["text"]
    assert "Westbound" not in plan_text
    assert "204" not in plan_text
    assert plan_text.count("Phase ") == 3


def test_uncurated_project_keeps_the_default_junction_phases(
    built: tuple[Path, Path],
) -> None:
    """A project without a stored curation is unchanged (all four arms)."""
    rows = _movements(_AM_WINDOW)
    runner = FakeRunner(_sim_pairs(rows))

    result = _optimize(built, AM_PERIOD, rows, runner)

    assert result["status"] == "complete"
    assert [phase["name"] for phase in result["phases"]] == [
        "Northbound",
        "Eastbound",
        "Southbound",
        "Westbound",
    ]


# --- Curated arm names are the canonical metric keys ------------------------


class _NameKeyedRunner:
    """Canned metrics keyed by curated tokens: the shape the real runner emits."""

    def __init__(self, sim_pairs: dict, delay_by_approach: dict):
        self.sim_pairs = dict(sim_pairs)
        self.delay_by_approach = dict(delay_by_approach)

    def __call__(
        self, net_path, routes_path, additional_paths, out_dir, seed, end_s
    ) -> dict:
        return {
            "avg_delay_s": 12.0,
            "avg_delay_per_approach": dict(self.delay_by_approach),
            "avg_queue_veh": 1.0,
            "queue_per_approach": dict(self.delay_by_approach),
            "throughput_vph": 500.0,
            "max_queue_veh": 2.0,
            "inserted": 300,
            "completed": 250,
            "teleports": 0,
            "collisions": 0,
            "sim_pairs": dict(self.sim_pairs),
        }


def test_metrics_and_geh_are_keyed_by_curated_arm_names(
    tmp_path: Path, diagonal_arm_net: Path
) -> None:
    """Regression: a named diagonal arm must not split observed from simulated.

    Reproduces the live failure on a curation-named junction: observed counts
    (curated tokens ``northbound/southbound/...``) were compared with simulated
    pairs keyed by raw edge ids (``-358358371#2``/...), so every pair read
    ``(0 vs observed)`` and the report said ``does_not_match, 0%``; the same
    seam left ``avg_delay_per_approach`` empty/edge-keyed. The optimizer must
    pass the curation's token map into the metrics path, making the curated
    names the canonical keys on BOTH sides.
    """
    # A project tree the optimizer can work in: the diagonal net plus the plain
    # files the enforcer variant is rebuilt from.
    plain_prefix = tmp_path / "plain" / "base"
    net_path = tmp_path / "net" / "net.net.xml"
    net_path.parent.mkdir(parents=True)
    net_path.write_bytes(diagonal_arm_net.read_bytes())
    plain_prefix.parent.mkdir(parents=True)
    source_dir = diagonal_arm_net.parent / "diagonal"
    for suffix in PLAIN_SUFFIXES:
        source = source_dir / f"diagonal.{suffix}.xml"
        if source.is_file():
            shutil.copy2(source, plain_prefix.parent / f"base.{suffix}.xml")

    net = load_net(net_path)
    names = {
        "201": "northbound",
        "202": "eastbound",
        "203": "southbound",
        "204": "westbound",
    }
    document = default_intersection(net, center_junctions=JUNCTION_ID)
    curated = replace(
        document,
        edges={
            edge_id: EdgeCuration(
                name=names.get(edge_id, entry.name), role=entry.role
            )
            for edge_id, entry in document.edges.items()
        },
    )
    save_intersection(intersection_path(tmp_path), curated)

    # Observed demand in the curated tokens, exactly as an upload stores it.
    rows = [
        CountsRow(
            None,
            names[movement.from_edge_id],
            movement.turn,
            _AM_WINDOW[0],
            _AM_WINDOW[1],
            "car",
            100,
        )
        for movement in curated_movements(curated, net)
    ]
    # eval_s / covered_seconds = 1800 / 3600 = 0.5, so 100 observed -> 50 sim.
    sim_pairs = {(row.approach, row.turn): 50 for row in rows}
    delay = {token: 12.0 for token in names.values()}
    runner = _NameKeyedRunner(sim_pairs, delay)

    result = optimize_period(
        net_path,
        plain_prefix,
        JUNCTION_ID,
        rows,
        AM_PERIOD,
        config,
        None,
        runner=runner,
    )

    assert result["status"] == "complete", result
    curated_tokens = set(names.values())

    # 1. GEH pairs are keyed by the curated names on both sides, and the two
    #    sides are the same token (observed 100 scaled to 50 == simulated 50).
    pairs = result["validation"]["pairs"]
    assert {pair["approach"] for pair in pairs} == curated_tokens
    assert result["validation"]["status"] == "matches"
    for pair in pairs:
        assert pair["observed"] == pair["simulated"] == 50, pair

    # 2. The per-approach metrics use the same names, not edge ids.
    for side in ("before", "after"):
        metrics = result[side]["metrics_mean"]
        assert set(metrics["avg_delay_per_approach"]) == curated_tokens
        assert set(metrics["queue_per_approach"]) == curated_tokens
        assert not any(
            key in names for key in metrics["avg_delay_per_approach"]
        ), metrics["avg_delay_per_approach"]
