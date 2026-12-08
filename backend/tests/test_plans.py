"""Tests for the human-executable plan text (Task 2.14, addendum P.4).

Pure formatting, so every input is a canned `optimize_period` result written
literally here — no SUMO, no network, no files. The canned numbers are the
single-approach phase shape the optimizer now produces (addendum P.2/P.4): one
phase per approach, in plan order.

* Free cycle: 30 + 20 + 10 s greens and 3 phases × (3 + 1) s clearance = 72 s.
* Operator cycle: 180 s fixed, split 101 + 56 + 11 s + 3 × 4 s = 180 s.
* Improvement arithmetic for the AM result: ``24 - 38 = -14`` s delay,
  ``4 - 6 = -2`` veh queue, ``900 - 800 = +100`` veh/h throughput.
* GEH percentage ``85.7`` prints as ``86`` with ``:.0f``.

The plan dataclass comes from Task 2.6 (and is converted with ``asdict`` here)
because that is what an in-memory optimizer result carries; the signalized case
uses a plain dict plan to prove both forms are accepted. Every plan text is
checked line by line, so a phase that is dropped or reordered fails the test.
"""

from dataclasses import asdict

from app.demand.expand import Assumption
from app.optimize.verdict import verdict_not_feasible
from app.optimize.webster import TimingPhase, TimingPlan
from app.plans.generate import (
    assumptions_text,
    enforcer_plan_text,
    plan_header,
    plans_payload,
    signalized_plan_text,
)

# config.SCORE_WEIGHTS, the objective in force for the fixture runs.
WEIGHTS = {"w1": 1.0, "w2": 1.0, "w3": 0.05}

# The three footer lines both texts must end with, verbatim.
SOURCE_LINE = (
    "Source: microsimulation (SUMO) — simulated estimate, not a field measurement."
)
# 85.7% -> "86" with :.0f.
VALIDATION_LINE = "Validation: matches at approach level (86% of values GEH<5)"
# 1.0 -> "1", 0.05 -> "0.05" with :g.
OBJECTIVE_LINE = (
    "Objective: min w1*avg_delay + w2*avg_queue - w3*throughput, "
    "weights 1, 1, 0.05"
)
# The verdict closes every plan text (prints carry the decision).
RECOMMENDATION_LINE = (
    "Recommendation: Use this rotation. Expected average delay: "
    "38 -> 24 seconds (simulated)."
)
KEEP_CURRENT_TEXT = (
    "Not recommended here — the current control performs better at these "
    "volumes. Keep the current arrangement."
)
NOT_FEASIBLE_TEXT = (
    "This junction cannot be run one direction at a time at these volumes: "
    "total Y = 1.68 (Surasak Road 0.42, Sathon Road 0.42, Silom Road 0.42, "
    "Rama IV Road 0.42). Options: add a lane on Surasak Road, divert some "
    "traffic, or keep the current control."
)

# docs/api.md `PlanOutput`, field for field.
PLAN_OUTPUT_KEYS = {
    "period_id",
    "period_label",
    "window",
    "kind",
    "plan",
    "text",
    "recommendation",
    "baseline",
    "before",
    "after",
    "improvement",
    "validation",
    "demand_basis",
    "assumptions",
    "objective",
    "weights",
    "generated_at",
}

TURN_SPLIT = Assumption(
    "turn_split",
    "no turn breakdown in data — assumed split",
    editable=True,
    values={"T": 0.7, "R": 0.15, "L": 0.15},
)
CLASS_ALL_CAR = Assumption(
    "class_all_car",
    "no class breakdown in data — all counted vehicles simulated as 'car'",
    editable=False,
)

# docs/api.md `Metrics`: the 15 fields a plan's before/after must carry.
METRICS_KEYS = {
    "avg_delay_s",
    "avg_delay_per_approach",
    "avg_queue_veh",
    "max_queue_veh",
    "queue_per_approach",
    "throughput_vph",
    "inserted",
    "completed",
    "teleports",
    "collisions",
    "warmup_s",
    "eval_s",
    "seeds",
    "score",
    "weights",
}


def _run(label: str, delay: float, queue: float, throughput: float) -> dict:
    """The shape `evaluate_across_seeds` (Task 2.10) reports for one scenario.

    ``metrics_mean`` is the full 15-field `Metrics` body: next to the scalar
    means the aggregator carries the per-approach means and the run constants
    (warm-up/evaluation windows, seeds, mean score, weights).
    """
    return {
        "label": label,
        "seeds": [3, 7, 11],
        "scores": [0.0, 0.0, 0.0],
        "metrics_mean": {
            "avg_delay_s": delay,
            "avg_delay_per_approach": {"E": delay + 2.0, "N": delay - 2.0},
            "avg_queue_veh": queue,
            "max_queue_veh": queue + 1.0,
            "queue_per_approach": {"E": queue, "N": queue},
            "throughput_vph": throughput,
            "inserted": 600,
            "completed": 590,
            "teleports": 0,
            "collisions": 0,
            "warmup_s": 300,
            "eval_s": 1800,
            "seeds": [3, 7, 11],
            "score": 0.0,
            "weights": dict(WEIGHTS),
        },
        "score_mean": 0.0,
        "score_std": 0.0,
        "weights": dict(WEIGHTS),
        "cache_hits": 0,
    }


def _phase_plan() -> TimingPlan:
    """30 + 20 + 10 + 3 * (3 + 1) = 72 s; three single-approach phases."""
    return TimingPlan(
        cycle_s=72,
        cycle_source="webster",
        yellow_s=3.0,
        all_red_s=1.0,
        phases=[
            TimingPhase(
                "Northbound", 30, movements=[["201", "-203"], ["201", "-202"]]
            ),
            TimingPhase("Eastbound", 20, movements=[["202", "-204"]]),
            TimingPhase("Southbound", 10, movements=[["203", "-201"]]),
        ],
        min_green_s=7,
        max_cycle_s=240,
    )


def _enforcer_result(assumptions: list | None = None) -> dict:
    """Canned AM result for a junction the optimizer converted to a signal.

    ``after.label == "enforcer"`` is what makes the plan text use the
    hold-traffic wording (Task 2.13's candidate scenario label).
    """
    return {
        "status": "complete",
        "period_id": "am_peak",
        "period_label": "AM Peak",
        "window": "07:00-09:00",
        "demand_basis": "observed totals + assumed splits",
        "assumptions": list(assumptions or []),
        "weights": dict(WEIGHTS),
        "seeds": [3, 7, 11],
        "before": _run("before", 38.0, 6.0, 800.0),
        "after": _run("enforcer", 24.0, 4.0, 900.0),
        "recommendation": {
            "kind": "apply_rotation",
            "text": (
                "Use this rotation. Expected average delay: "
                "38 -> 24 seconds (simulated)."
            ),
        },
        # The explicit comparison baseline (default): no signal or officer.
        "baseline": {
            "mode": "unregulated",
            "description": "unregulated junction (no signal or officer)",
            "cycle_s": None,
            "phases": [],
        },
        "plan": _phase_plan(),
        "cycle_source": "webster",
        "validation": {
            "status": "matches",
            "level": "approach",
            "pct_under_5": 85.7,
            "pairs": [],
        },
        "cache_hits": 0,
        "wall_time_s": 1.0,
    }


def _signalized_result() -> dict:
    """Same numbers, already existing signal: label ``candidate``, dict plan."""
    result = _enforcer_result()
    result["after"] = _run("candidate", 24.0, 4.0, 900.0)
    result["plan"] = asdict(_phase_plan())
    return result


def _operator_result() -> dict:
    """Operator-set 180 s cycle: 101 + 56 + 11 + 3 * 4 = 180 s."""
    result = _enforcer_result()
    result["plan"] = TimingPlan(
        cycle_s=180,
        cycle_source="operator",
        yellow_s=3.0,
        all_red_s=1.0,
        phases=[
            TimingPhase(
                "Northbound", 101, movements=[["201", "-203"], ["201", "-202"]]
            ),
            TimingPhase("Eastbound", 56, movements=[["202", "-204"]]),
            TimingPhase("Southbound", 11, movements=[["203", "-201"]]),
        ],
        min_green_s=7,
        max_cycle_s=240,
    )
    result["cycle_source"] = "operator"
    return result


def test_enforcer_plan_text_holds_one_approach_per_phase() -> None:
    text = enforcer_plan_text(_enforcer_result())
    lines = text.splitlines()

    assert lines[0] == "Intersection: Intersection"
    assert lines[1] == "Period: 07:00-09:00 (AM Peak)"
    # One line per phase, in plan order, each naming its own approach.
    assert (
        "  Phase 1: Hold Northbound 30 seconds (all turns allowed)" in lines
    )
    assert "  Phase 2: Hold Eastbound 20 seconds (all turns allowed)" in lines
    assert "  Phase 3: Hold Southbound 10 seconds (all turns allowed)" in lines
    # 3 phases * (3 s yellow + 1 s all-red) = 12 s of clearance per cycle.
    assert "  Cycle: 72 seconds + 4 seconds clearance per change" in lines
    # 38 s -> 24 s, rounded to whole seconds.
    assert "Expected: avg delay 38s -> 24s (simulated)" in lines

    # The disclosure block is mandatory: simulated source, GEH verdict WITH its
    # level, and the objective the plan was chosen by (AGENTS.md §9, §10).
    assert lines[-5] == ""
    assert lines[-4:-1] == [SOURCE_LINE, VALIDATION_LINE, OBJECTIVE_LINE]
    # The verdict is the final line, so a printout carries the decision.
    assert lines[-1] == RECOMMENDATION_LINE
    assert "simulated estimate" in text
    # No assumption block for full-format demand.
    assert "Demand basis" not in text


def test_plan_text_names_the_explicit_comparison_baseline() -> None:
    """Expected, then Compared with, then the closing verdict (product order)."""
    for result, text in (
        (_enforcer_result(), enforcer_plan_text(_enforcer_result())),
        (_signalized_result(), signalized_plan_text(_signalized_result())),
    ):
        lines = text.splitlines()
        assert (
            "Compared with: unregulated junction (no signal or officer)" in lines
        )
        expected = next(
            index for index, line in enumerate(lines) if line.startswith("Expected:")
        )
        compared = lines.index(
            "Compared with: unregulated junction (no signal or officer)"
        )
        assert expected < compared
        assert compared < len(lines) - 1  # still before the final verdict
        assert result["baseline"]["mode"] == "unregulated"


def test_plan_text_shows_the_entered_plan_as_the_comparison() -> None:
    result = _enforcer_result()
    result["baseline"] = {
        "mode": "entered",
        "description": (
            "your entered current plan (cycle 78 s — Northbound 40 s, "
            "Eastbound 30 s)"
        ),
        "cycle_s": 78,
        "phases": [
            {"name": "Northbound", "green_s": 40},
            {"name": "Eastbound", "green_s": 30},
        ],
    }

    text = enforcer_plan_text(result)

    assert (
        "Compared with: your entered current plan (cycle 78 s — "
        "Northbound 40 s, Eastbound 30 s)" in text
    )


def test_a_stored_result_without_a_baseline_gets_no_compared_line() -> None:
    result = _enforcer_result()
    del result["baseline"]

    assert "Compared with:" not in enforcer_plan_text(result)
    # plans_payload stays additive: no key, no invented description.
    payload = plans_payload([result], "Fixture crossing")
    assert "baseline" not in payload["plans"][0]


def test_signalized_plan_text_frames_the_same_greens_as_signal_timing() -> None:
    text = signalized_plan_text(_signalized_result())
    lines = text.splitlines()

    assert lines[0] == "Intersection: Intersection"
    assert lines[1] == "Period: 07:00-09:00 (AM Peak)"
    assert "  Phase 1: Green to Northbound 30s (+3s yellow, 1s all-red)" in lines
    assert "  Phase 2: Green to Eastbound 20s (+3s yellow, 1s all-red)" in lines
    assert "  Phase 3: Green to Southbound 10s (+3s yellow, 1s all-red)" in lines
    assert "  Cycle: 72 seconds + 4 seconds clearance per change" in lines
    assert "Expected: avg delay 38s -> 24s (simulated)" in lines
    assert lines[-4:-1] == [SOURCE_LINE, VALIDATION_LINE, OBJECTIVE_LINE]
    assert lines[-1] == RECOMMENDATION_LINE


def test_keep_current_verdict_is_the_final_line_and_still_shows_the_rotation() -> None:
    result = _enforcer_result()
    result["after"]["score_mean"] = result["before"]["score_mean"] + 5.0
    result["recommendation"] = {"kind": "keep_current", "text": KEEP_CURRENT_TEXT}

    text = enforcer_plan_text(result)

    # The rotation is still proposed with its greens; only the verdict says no.
    assert "Phase 1: Hold Northbound 30 seconds" in text
    assert text.splitlines()[-1] == f"Recommendation: {KEEP_CURRENT_TEXT}"


def test_not_feasible_verdict_lists_the_capacity_facts_and_options() -> None:
    recommendation = verdict_not_feasible(
        ["Surasak Road", "Sathon Road", "Silom Road", "Rama IV Road"],
        [0.42, 0.42, 0.42, 0.42],
    )

    assert recommendation == {"kind": "not_feasible", "text": NOT_FEASIBLE_TEXT}
    assert recommendation["text"].index("Surasak Road") < recommendation[
        "text"
    ].index("Sathon Road")
    assert "Options: add a lane on Surasak Road, divert some traffic, or keep " in (
        recommendation["text"]
    )


def test_operator_cycle_is_marked_operator_set_in_both_texts() -> None:
    result = _operator_result()

    for text in (enforcer_plan_text(result), signalized_plan_text(result)):
        # The operator chose the cycle; the tool only split it.
        assert "Cycle: 180 seconds (operator-set — split by demand)" in text
        assert "Cycle: 180 seconds +" not in text
        assert "  Phase 1: " in text and "101" in text
        assert SOURCE_LINE in text


def test_assumptions_are_repeated_in_the_plan_text_when_present() -> None:
    assumptions = [TURN_SPLIT, CLASS_ALL_CAR]
    block = assumptions_text(assumptions)
    lines = block.splitlines()

    assert lines[0] == (
        "Demand basis: observed totals + assumed splits "
        "(assumed values are editable in the demand page):"
    )
    assert lines[1] == "- turn_split: no turn breakdown in data — assumed split"
    assert lines[2] == (
        "- class_all_car: no class breakdown in data — all counted vehicles "
        "simulated as 'car'"
    )
    assert len(lines) == 3

    # The plan text carries the same disclosure, generated from the result's
    # own list (a JSON round trip to plain dicts must read identically).
    plan_text = enforcer_plan_text(_enforcer_result(assumptions))
    assert "Demand basis: observed totals + assumed splits" in plan_text
    assert "- turn_split: no turn breakdown in data — assumed split" in plan_text
    assert assumptions_text([asdict(assumption) for assumption in assumptions]) == block
    # ... and the footer plus verdict still close the text.
    assert plan_text.splitlines()[-4:] == [
        SOURCE_LINE,
        VALIDATION_LINE,
        OBJECTIVE_LINE,
        RECOMMENDATION_LINE,
    ]


def test_absent_assumptions_produce_no_demand_basis_line() -> None:
    assert assumptions_text([]) == ""

    for text in (
        enforcer_plan_text(_enforcer_result()),
        signalized_plan_text(_signalized_result()),
    ):
        assert "Demand basis" not in text
        assert "assumed" not in text


def test_plans_payload_keys_match_the_api_plan_output_schema() -> None:
    result = _enforcer_result()
    payload = plans_payload([result], "National Ave x Tupi St")

    assert set(payload) == {"generated_at", "project", "plans"}
    assert payload["project"] == "National Ave x Tupi St"
    assert len(payload["plans"]) == 1

    plan = payload["plans"][0]
    assert set(plan) == PLAN_OUTPUT_KEYS
    assert plan["kind"] == "enforcer"
    assert plan["period_id"] == "am_peak"
    assert plan["period_label"] == "AM Peak"
    assert plan["window"] == "07:00-09:00"
    assert plan["text"] == enforcer_plan_text(
        _enforcer_result(), name="National Ave x Tupi St"
    )
    assert plan["text"].startswith("Intersection: National Ave x Tupi St\n")
    assert plan["recommendation"]["kind"] == "apply_rotation"
    # The payload verdict is the same text that closes the plan.
    assert plan["text"].splitlines()[-1] == (
        f"Recommendation: {plan['recommendation']['text']}"
    )

    # The plan is a plain dict, not the Task 2.6 dataclass (JSON payload).
    assert plan["plan"]["cycle_s"] == 72
    assert plan["plan"]["phases"][0] == {
        "name": "Northbound",
        "green_s": 30,
        "left_turns": "permitted",
        "movements": [["201", "-203"], ["201", "-202"]],
    }

    assert plan["before"]["avg_delay_s"] == 38.0
    assert plan["after"]["avg_delay_s"] == 24.0
    # Both sides of the comparison carry the FULL Metrics contract (15 fields),
    # so a client can read before/after exactly like a /simulate metrics body.
    assert set(plan["before"]) == METRICS_KEYS
    assert set(plan["after"]) == METRICS_KEYS
    # after - before: 24 - 38 = -14, 4 - 6 = -2, 900 - 800 = +100.
    assert plan["improvement"] == {
        "delay_delta_s": -14.0,
        "queue_delta_veh": -2.0,
        "throughput_delta_vph": 100.0,
    }
    assert plan["validation"]["level"] == "approach"
    assert plan["demand_basis"] == "observed totals + assumed splits"
    assert plan["assumptions"] == []
    assert plan["objective"] == "min w1*avg_delay + w2*avg_queue - w3*throughput"
    assert plan["weights"] == WEIGHTS
    assert plan["generated_at"] == payload["generated_at"]


def test_payload_kind_follows_the_scenario_and_skips_incomplete_periods() -> None:
    no_data = {
        "status": "no_data",
        "period_id": "midday",
        "period_label": "Midday",
        "window": "11:00-14:00",
        "message": "no counts for period midday",
        "demand_basis": "observed (full)",
        "assumptions": [],
    }
    payload = plans_payload([_signalized_result(), no_data], "Fixture crossing")

    assert [plan["period_id"] for plan in payload["plans"]] == ["am_peak"]
    plan = payload["plans"][0]
    assert plan["kind"] == "signalized"
    assert "Green to Northbound" in plan["text"]
    # An assumed-values result must say so in the payload's own list, not only
    # in the text.
    assumed = plans_payload([_enforcer_result([TURN_SPLIT])], "Fixture crossing")
    assert assumed["plans"][0]["assumptions"] == [
        {
            "kind": "turn_split",
            "detail": "no turn breakdown in data — assumed split",
            "editable": True,
            "values": {"T": 0.7, "R": 0.15, "L": 0.15},
        }
    ]


def test_plan_header_names_the_intersection_and_the_period() -> None:
    assert plan_header("National Ave x Tupi St", "07:00-09:00", "AM Peak") == (
        "Intersection: National Ave x Tupi St\nPeriod: 07:00-09:00 (AM Peak)"
    )
