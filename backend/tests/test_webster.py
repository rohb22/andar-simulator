"""Tests for the Webster baselines (docs/tasks/phase-2.md Task 2.6 and the
addendum Task P.2 K-phase extension).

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
    phase_y_for_plan,
    webster_phases,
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
    return {phase.name: phase.green_s for phase in plan.phases}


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


# --- K single-approach phases (addendum Task P.2) --------------------------


def test_three_phase_free_cycle_matches_the_worked_example():
    # phase_y = [.40, .30, .10] -> Y = .80, K = 3 phases.
    # L    = 3 * (3 + 1) = 12 s (one interchange per phase)
    # C    = (1.5 * 12 + 5) / (1 - 0.80) = 23 / 0.20 = 115 s
    # G    = 115 - 12 = 103 s
    # g1   = round(103 * .40 / .80) = round(51.5)  = 52  (half-even -> 52)
    # g2   = round(103 * .30 / .80) = round(38.625) = 39
    # g3   = round(103 * .10 / .80) = round(12.875) = 13
    # Σg   = 104, one second over the 103 s of green -> the residual (-1) goes
    # to the busiest phase (phase 1), so g1 = 51.
    # Final: 51 + 39 + 13 + 12 = 115 s; every green is above MIN_GREEN_S = 7.
    plan = webster_phases([0.40, 0.30, 0.10], config)

    assert isinstance(plan, TimingPlan)
    assert plan.cycle_s == 115
    assert plan.cycle_source == "webster"
    assert [phase.green_s for phase in plan.phases] == [51, 39, 13]
    assert sum(phase.green_s for phase in plan.phases) + 12 == plan.cycle_s
    # The plan is self-consistent with the config it was built from.
    assert plan.yellow_s == config.YELLOW_S
    assert plan.all_red_s == config.ALL_RED_S
    assert plan.min_green_s == config.MIN_HOLD_S
    assert plan.max_cycle_s == config.MAX_CYCLE_S
    # The plan is floored by the operator's hold (the config default here).
    assert plan.min_green_s == config.MIN_HOLD_S
    # Unnamed phases get the "Phase n" defaults; movements belong to P.4.
    assert [phase.name for phase in plan.phases] == [
        "Phase 1",
        "Phase 2",
        "Phase 3",
    ]
    assert all(phase.left_turns == "permitted" for phase in plan.phases)
    assert all(phase.movements == [] for phase in plan.phases)


def test_operator_cycle_is_kept_exactly_and_split_across_three_phases():
    # Y = .45 + .25 + .05 = .75; L = 3 * (3 + 1) = 12 s; C = 180 s (operator).
    # G    = 180 - 12 = 168 s
    # g1   = round(168 * .45 / .75) = round(100.8) = 101
    # g2   = round(168 * .25 / .75) = round(56.0)  = 56
    # g3   = round(168 * .05 / .75) = round(11.2)  = 11
    # Σg   = 168 exactly, so there is no rounding residual.
    # 101 + 56 + 11 + 12 = 180 s: the operator's cycle is never changed.
    plan = webster_phases(
        [0.45, 0.25, 0.05],
        config,
        fixed_cycle_s=180,
        names=["Northbound", "Eastbound", "Southbound"],
    )

    assert plan.cycle_s == 180
    assert plan.cycle_source == "operator"
    assert [phase.green_s for phase in plan.phases] == [101, 56, 11]
    assert [phase.name for phase in plan.phases] == [
        "Northbound",
        "Eastbound",
        "Southbound",
    ]
    assert sum(phase.green_s for phase in plan.phases) + 12 == 180


def test_low_demand_three_phase_plan_is_floored_to_the_minimum_cycle():
    # The Webster formula alone would ask for 23 / (1 - .006) = 23.1 s.
    # A stand-in config with MIN_CYCLE_S = 15 s exposes the K-phase floor;
    # with the real MIN_CYCLE_S = 45 s the clamp would already be above it.
    tight_cfg = SimpleNamespace(
        YELLOW_S=3.0,
        ALL_RED_S=1.0,
        MIN_GREEN_S=7,
        MIN_CYCLE_S=15,
        MAX_CYCLE_S=240,
    )
    # min_cycle = K * (MIN_GREEN_S + YELLOW_S + ALL_RED_S) = 3 * (7 + 3 + 1)
    # = 33 s: each single-approach phase needs its own green + clearance.
    # G = 33 - 3 * 4 = 21 s; equal ratios -> 7 s each, exactly the minimum.
    plan = webster_phases([0.002, 0.002, 0.002], tight_cfg)

    assert plan.cycle_s == 33
    assert [phase.green_s for phase in plan.phases] == [7, 7, 7]
    assert plan.cycle_s == sum(phase.green_s for phase in plan.phases) + 12


def test_five_phase_floor_bumps_a_45_s_free_cycle_to_70_s():
    # Y = .005 -> Webster C = 35 / (1 - .005) = 35.2 -> clamped to 45 s, but
    # five single-approach phases need 5 * (10 + 4) = 70 s with the default
    # 10 s hold. G = 70 - 20 = 50 s, so every phase gets exactly the 10 s hold.
    plan = webster_phases([0.001] * 5, config)

    assert plan.cycle_s == 70
    assert [phase.green_s for phase in plan.phases] == [10, 10, 10, 10, 10]


def test_a_starved_phase_is_lifted_to_the_minimum_hold():
    # Operator 90 s: Y = .701, L = 12 s, G = 78 s.
    # g1 = round(78 * .400 / .701) = round(44.51) = 45
    # g2 = round(78 * .300 / .701) = round(33.38) = 33
    # g3 = round(78 * .001 / .701) = round(0.11)  = 0
    # Σg = 78, no residual; g3 is lifted to the 10 s hold and the busiest
    # phase pays: g1 = 45 - 10 = 35. Final 35 + 33 + 10 + 12 = 90 s.
    plan = webster_phases([0.400, 0.300, 0.001], config, fixed_cycle_s=90)

    assert plan.cycle_s == 90
    assert [phase.green_s for phase in plan.phases] == [35, 33, 10]


def test_saturated_k_phase_demand_raises():
    # Y = .50 + .48 = .98 >= FREE_CYCLE_MAX_Y = .97: no useful free cycle.
    with pytest.raises(WebsterUnsatError) as excinfo:
        webster_phases([0.50, 0.48], config)
    assert "saturated" in str(excinfo.value)

    # An operator cycle allows up to Y = 1.0 exclusive: .97 still splits.
    plan = webster_phases([0.50, 0.47], config, fixed_cycle_s=120)
    assert plan.cycle_s == 120
    assert plan.cycle_source == "operator"

    # Y = 1.0 -> demand exceeds capacity at any cycle length.
    with pytest.raises(WebsterUnsatError):
        webster_phases([0.50, 0.50], config, fixed_cycle_s=120)


def test_operator_cycle_below_the_phase_floor_raises():
    # Three phases need 3 * (7 + 3 + 1) = 33 s. A 20 s operator cycle is inside
    # the stand-in 15..240 s bounds but cannot fit three green+clearance pairs.
    tight_cfg = SimpleNamespace(
        YELLOW_S=3.0,
        ALL_RED_S=1.0,
        MIN_GREEN_S=7,
        MIN_CYCLE_S=15,
        MAX_CYCLE_S=240,
    )
    with pytest.raises(WebsterUnsatError) as excinfo:
        webster_phases([0.20, 0.10, 0.10], tight_cfg, fixed_cycle_s=20)
    assert "too short for 3 single-approach phases" in str(excinfo.value)


def test_operator_cycle_outside_the_allowed_range_is_a_caller_error():
    # Never clamped silently: out of range is a ValueError, as for two phases.
    with pytest.raises(ValueError) as excinfo:
        webster_phases([0.20, 0.10], config, fixed_cycle_s=300)
    assert "outside the allowed" in str(excinfo.value)


def test_more_phases_than_the_max_cycle_can_serve_is_refused():
    # 22 phases with the default 10 s hold need 22 * (10 + 4) = 308 s
    # > MAX_CYCLE_S = 240 s: this junction cannot be served one approach per
    # phase (merged phases are future work). The message names the hold and the
    # cycle so the operator knows which bound to move.
    with pytest.raises(ValueError) as excinfo:
        webster_phases([0.01] * 22, config)
    message = str(excinfo.value)
    assert "minimum hold 10 s does not fit 22 phases" in message
    assert "240 s cycle" in message


def test_a_hold_that_cannot_fit_is_a_plain_caller_error():
    # A stand-in config whose max cycle is 60 s: 3 phases with a 20 s hold need
    # 3 * (20 + 4) = 72 s > 60 s. The message tells the operator what to change.
    tight_cfg = SimpleNamespace(
        YELLOW_S=3.0,
        ALL_RED_S=1.0,
        MIN_GREEN_S=7,
        MIN_HOLD_S=10,
        MIN_CYCLE_S=15,
        MAX_CYCLE_S=60,
    )
    with pytest.raises(ValueError) as excinfo:
        webster_phases([0.20, 0.10, 0.10], tight_cfg, min_hold_s=20)
    assert (
        str(excinfo.value)
        == "minimum hold 20 s does not fit 3 phases within a 60 s cycle — "
        "lower the hold or raise the cycle"
    )


def test_operator_hold_raises_every_short_green():
    # y = [.10, .05, .01] at 100 s: Y = .16, G = 88 s.
    # Proportional split (rounded): 55, 28, 6, residual -1 to the busiest ->
    # 54, 28, 6. Phase 3 is below the 20 s hold, so it is lifted to 20 and the
    # busiest phase pays (54 - 14 = 40).
    plan = webster_phases(
        [0.10, 0.05, 0.01], config, fixed_cycle_s=100, min_hold_s=20
    )

    assert plan.cycle_s == 100
    assert plan.min_green_s == 20
    assert [phase.green_s for phase in plan.phases] == [40, 28, 20]


def test_empty_phase_list_zero_demand_and_name_mismatch_are_rejected():
    with pytest.raises(ValueError) as excinfo:
        webster_phases([], config)
    assert "at least one phase" in str(excinfo.value)

    # Y = 0: nothing to split, so no plan is invented.
    with pytest.raises(ValueError) as excinfo:
        webster_phases([0.0, 0.0, 0.0], config)
    assert "nothing to split" in str(excinfo.value)

    with pytest.raises(ValueError) as excinfo:
        webster_phases([0.2, 0.1], config, names=["Only one"])
    assert "one name" in str(excinfo.value)


def test_phase_y_for_plan_uses_each_approachs_own_demand_and_lanes():
    # 900 PCU/h over 2 lanes = 450 PCU/h/lane -> 450 / 1800 = 0.25
    # 300 PCU/h over 1 lane  = 300 PCU/h/lane -> 300 / 1800 = 0.16667
    ratios = phase_y_for_plan(
        {"201": 900, "202": 300}, {"201": 2, "202": 1}, ["201", "202"]
    )
    assert ratios == pytest.approx([0.25, 300 / 1800])

    # Edge cases, all without inventing demand:
    # - no counts for the edge -> 0.0
    # - no lane count -> treated as one lane: 1800 / 1800 = 1.0
    # - a phase with no edge yet (None) -> 0.0
    # - no phases -> no ratios
    assert phase_y_for_plan({}, {}, ["201"]) == [0.0]
    assert phase_y_for_plan({"201": 1800}, {}, ["201"]) == pytest.approx([1.0])
    assert phase_y_for_plan({"201": 900}, {"201": 2}, [None]) == [0.0]
    assert phase_y_for_plan({}, {}, []) == []

    # Pure: the mappings are not modified.
    pcu = {"201": 900}
    lanes = {"201": 2}
    phase_y_for_plan(pcu, lanes, ["201"])
    assert pcu == {"201": 900}
    assert lanes == {"201": 2}
