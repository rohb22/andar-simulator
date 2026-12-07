"""Tests for the Webster two-phase baseline (docs/tasks/phase-2.md Task 2.6).

The arithmetic is the point: each worked example below is hand-computed in a
comment so a formula change cannot pass silently. All flows are PCU/h per
approach and all approaches have one lane unless stated otherwise.
"""

from types import SimpleNamespace

import pytest

from app import config
from app.demand.csv_parse import CountsRow
from app.optimize.webster import (
    TimingPlan,
    WebsterUnsatError,
    pcu_rates_by_approach,
    webster_two_phase,
)

# The worked examples of Task 2.6.
WORKED_PCU = {"N": 800, "S": 600, "E": 400, "W": 300}
ONE_LANE_EACH = {"N": 1, "S": 1, "E": 1, "W": 1}

HOUR = 3600


def _row(approach, turn, class_id, count, start_hour=7, end_hour=8) -> CountsRow:
    """One full-format count row; hours are clock hours (7 -> 07:00)."""
    return CountsRow(
        None,
        approach,
        turn,
        int(start_hour * HOUR),
        int(end_hour * HOUR),
        class_id,
        count,
    )


def _greens(plan: TimingPlan) -> dict[str, int]:
    return {phase.street: phase.green_s for phase in plan.phases}


def test_pcu_rates_sum_all_turns_and_classes_and_scale_to_the_hour():
    rows = [
        # N: 300 cars (PCU 1.0) + 100 jeepneys (PCU 1.5) = 300 + 150 = 450 PCU
        _row("N", "T", "car", 300),
        _row("N", "L", "jeepney", 100),
        # E: 900 motorcycles (PCU 0.5) = 450 PCU
        _row("E", "T", "motorcycle", 900),
    ]
    # 450 PCU in 3600 s -> 450 * 3600 / 3600 = 450 PCU/h; same on N and E.
    rates = pcu_rates_by_approach(rows, covered_seconds=HOUR)
    assert rates == pytest.approx({"N": 450.0, "E": 450.0})

    # The same counts over two counted hours are half the hourly rate:
    # 450 * 3600 / 7200 = 225 PCU/h.
    rates_two_hours = pcu_rates_by_approach(rows, covered_seconds=2 * HOUR)
    assert rates_two_hours == pytest.approx({"N": 225.0, "E": 225.0})


def test_free_cycle_matches_the_worked_example():
    # y_NS = max(800, 600) / (1 * 1800) = 0.4444
    # y_EW = max(400, 300) / (1 * 1800) = 0.2222
    # Y    = 0.4444 + 0.2222 = 0.6667
    # L    = 2 * (3.0 + 1.0) = 8 s
    # C    = (1.5*8 + 5) / (1 - 0.6667) = 17 / 0.3333 = 51.0 -> 51 s
    # G    = 51 - 8 = 43 s
    # g_NS = round(43 * 0.4444 / 0.6667) = round(28.67) = 29 s
    # g_EW = 43 - 29 = 14 s
    plan = webster_two_phase(WORKED_PCU, ONE_LANE_EACH, config)

    assert isinstance(plan, TimingPlan)
    assert abs(plan.cycle_s - 51) <= 1
    assert plan.cycle_source == "webster"
    assert abs(_greens(plan)["NS"] - 29) <= 1
    assert abs(_greens(plan)["EW"] - 14) <= 1
    # The plan is self-consistent: greens + clearance == cycle.
    assert plan.cycle_s == sum(_greens(plan).values()) + 8
    assert plan.yellow_s == config.YELLOW_S
    assert plan.all_red_s == config.ALL_RED_S
    assert plan.min_green_s == config.MIN_GREEN_S
    assert plan.max_cycle_s == config.MAX_CYCLE_S
    assert all(phase.left_turns == "permitted" for phase in plan.phases)


def test_operator_cycle_is_kept_exactly_and_only_split():
    # Same flows: Y = 0.6667, L = 8 s, but C is fixed at 180 s:
    # G    = 180 - 8 = 172 s
    # g_NS = round(172 * 0.4444 / 0.6667) = round(114.67) = 115 s
    # g_EW = 172 - 115 = 57 s
    plan = webster_two_phase(
        WORKED_PCU, ONE_LANE_EACH, config, fixed_cycle_s=180
    )

    assert plan.cycle_s == 180
    assert plan.cycle_source == "operator"
    assert abs(_greens(plan)["NS"] - 115) <= 1
    assert abs(_greens(plan)["EW"] - 57) <= 1
    assert sum(_greens(plan).values()) + 8 == 180


def test_tiny_cross_street_demand_is_lifted_to_the_minimum_green():
    flows = {"N": 800, "S": 600, "E": 10, "W": 10}
    # y_NS = 800 / 1800 = 0.4444; y_EW = 10 / 1800 = 0.00556
    # Y    = 0.45; C = 17 / (1 - 0.45) = 30.9 -> clamped to MIN_CYCLE_S = 45 s
    # G    = 45 - 8 = 37 s
    # g_NS = round(37 * 0.4444 / 0.45) = round(36.54) = 37 s, leaving g_EW = 0
    # -> EW would be starved, so EW is clamped to MIN_GREEN_S = 7 s and
    #    g_NS is recomputed as 37 - 7 = 30 s.
    plan = webster_two_phase(flows, ONE_LANE_EACH, config)

    assert plan.cycle_s == config.MIN_CYCLE_S
    assert _greens(plan) == {"NS": 30, "EW": config.MIN_GREEN_S}
    assert plan.cycle_s == sum(_greens(plan).values()) + 8


def test_fixed_cycle_too_short_for_two_minimum_greens_raises():
    # A tighter config makes the constraint reachable: with MIN_CYCLE_S = 15 s
    # a 20 s operator cycle leaves G = 20 - 8 = 12 s, but two minimum greens
    # need 2 * 7 = 14 s.
    tight_cfg = SimpleNamespace(
        YELLOW_S=3.0,
        ALL_RED_S=1.0,
        MIN_GREEN_S=7,
        MIN_CYCLE_S=15,
        MAX_CYCLE_S=240,
    )
    with pytest.raises(WebsterUnsatError) as excinfo:
        webster_two_phase(WORKED_PCU, ONE_LANE_EACH, tight_cfg, fixed_cycle_s=20)

    assert "too short for two minimum greens plus clearance" in str(excinfo.value)


def test_saturated_free_cycle_raises_but_an_operator_cycle_may_still_fit():
    # y_NS = 1750 / 1800 = 0.9722 >= FREE_CYCLE_MAX_Y = 0.97 -> no free cycle.
    saturated = {"N": 1750, "S": 600, "E": 400, "W": 300}
    with pytest.raises(WebsterUnsatError) as excinfo:
        webster_two_phase(saturated, ONE_LANE_EACH, config)
    assert "saturated" in str(excinfo.value)

    # For an operator-set cycle the absolute limit is Y = 1.0 and
    # Y = 0.9722 + 0.2222 = 1.1944 -> also saturated. Even halving the EW demand
    # leaves Y = 0.9722 + 0.1111 = 1.0833, still at or above 1.0.
    with pytest.raises(WebsterUnsatError):
        webster_two_phase(
            {"N": 1750, "S": 600, "E": 200, "W": 150},
            ONE_LANE_EACH,
            config,
            fixed_cycle_s=180,
        )

    # Just below capacity the operator cycle is usable: with N = 1000,
    # y_NS = 0.5556, y_EW = 0.2222, Y = 0.7778 < 1.0.
    plan = webster_two_phase(
        {"N": 1000, "S": 600, "E": 400, "W": 300},
        ONE_LANE_EACH,
        config,
        fixed_cycle_s=180,
    )
    assert plan.cycle_s == 180
    assert plan.cycle_source == "operator"
