"""Tests for the bounded candidate grid (docs/tasks/phase-2.md Task 2.7 and the
addendum Task P.4 K-phase generalisation).

The worked Webster examples from Task 2.6 are reused: the free-cycle plan is
51 s with NS 29 / EW 14 (lost time L = 51 - 43 = 8 s, base NS share
29/43 = 0.6744), the operator plan is 180 s with NS 115 / EW 57 (L = 8 s,
base share 115/172 = 0.6686). For K = 2 the new rule (scale the first phase's
share, renormalize the rest) is arithmetic-identical to Task 2.7's (NS scaled,
EW takes the rest), so those numbers are unchanged and every expected number is
hand-computed in a comment. The K-phase tests at the end do the same for four
and five single-approach phases.

Rule (P.4): the first phase's share is scaled, and the remaining phases
renormalize over the leftover share. For K = 2 that is the legacy "NS scaled,
EW takes the rest"; for K > 2 the other phases keep their proportions to each
other.
"""

from dataclasses import replace

from app import config
from app.optimize.candidates import generate_candidates, validate_plan
from app.optimize.webster import (
    TimingPhase,
    TimingPlan,
    webster_phases,
    webster_two_phase,
)

WORKED_PCU = {"N": 800, "S": 600, "E": 400, "W": 300}
ONE_LANE_EACH = {"N": 1, "S": 1, "E": 1, "W": 1}


def _free_plan():
    return webster_two_phase(WORKED_PCU, ONE_LANE_EACH, config)


def _operator_plan():
    return webster_two_phase(
        WORKED_PCU, ONE_LANE_EACH, config, fixed_cycle_s=180
    )


def _pairs(plans):
    """(cycle, g_NS, g_EW) for each plan, in order."""
    result = []
    for plan in plans:
        greens = {phase.name: phase.green_s for phase in plan.phases}
        result.append((plan.cycle_s, greens["NS"], greens["EW"]))
    return result


def test_free_cycle_grid_is_bounded_valid_unique_and_contains_the_base():
    base = _free_plan()
    candidates = generate_candidates(base, config, config.MAX_CANDIDATES)

    # C_w = 51 -> the sweep is 31, 41, 51, 61, 71; both 31 and 41 clamp to
    # MIN_CYCLE_S = 45, so the unique cycle set is {45, 51, 61, 71}.
    # Four cycles * five splits = 20 raw candidates; all fit the minimum
    # greens here, so the base + 19 neighbours survive the 40 cap.
    assert 1 <= len(candidates) <= config.MAX_CANDIDATES
    assert {plan.cycle_s for plan in candidates} == {45, 51, 61, 71}

    # Every candidate is executable as-is.
    for plan in candidates:
        assert validate_plan(plan, config) == []
        greens = {phase.name: phase.green_s for phase in plan.phases}
        # Greens + L = cycle (L = 2 * (3 + 1) = 8 s).
        assert sum(greens.values()) + 8 == plan.cycle_s

    # The base plan itself is always present and nearest (sort key 0).
    assert candidates[0] == base
    assert base in candidates

    # No duplicate (cycle, g_NS).
    identities = [(plan.cycle_s, _pairs([plan])[0][1]) for plan in candidates]
    assert len(identities) == len(set(identities))


def test_max_n_truncates_to_the_nearest_candidates():
    base = _free_plan()
    full = generate_candidates(base, config, config.MAX_CANDIDATES)
    five = generate_candidates(base, config, 5)

    assert len(five) == 5
    # Same ordering, cut at five: the nearest by |C - C_w| + |s - 1|.
    assert five == full[:5]
    # Split offsets (0.0, 0.1, 0.2) are smaller than any cycle offset (>= 6),
    # so the five nearest are all at the 51 s cycle, nearest split first:
    #   s = 1.0 -> g_NS = round(43 * 29/43 * 1.0) = 29
    #   s = 0.9 -> round(43 * 0.6744 * 0.9) = round(26.10) = 26
    #   s = 1.1 -> round(43 * 0.6744 * 1.1) = round(31.90) = 32
    #   s = 0.8 -> round(43 * 0.6744 * 0.8) = round(23.20) = 23
    #   s = 1.2 -> round(43 * 0.6744 * 1.2) = round(34.80) = 35
    assert _pairs(five) == [
        (51, 29, 14),
        (51, 26, 17),
        (51, 32, 11),
        (51, 23, 20),
        (51, 35, 8),
    ]


def test_operator_cycle_is_held_fixed_and_only_the_split_is_searched():
    base = _operator_plan()
    candidates = generate_candidates(base, config, config.MAX_CANDIDATES)

    # One cycle (180 s the operator set, never varied) * five splits; all five
    # fit, so the candidate set is split-only.
    assert len(candidates) == 5
    assert {plan.cycle_s for plan in candidates} == {180}
    for plan in candidates:
        assert plan.cycle_source == "operator"
        assert plan.cycle_s == 180
        greens = {phase.name: phase.green_s for phase in plan.phases}
        # G = 180 - 8 = 172 s, so the greens always add up to 172.
        assert greens["NS"] + greens["EW"] == 172
        assert validate_plan(plan, config) == []

    assert candidates[0] == base
    # g_NS = round(172 * 115/172 * s) = round(115 * s):
    #   s = 1.0 -> 115; 0.9 -> 103.5 -> 104 (half-even); 1.1 -> 126.5 -> 126;
    #   0.8 -> 92; 1.2 -> 138. EW takes the rest of the 172 s.
    assert _pairs(candidates) == [
        (180, 115, 57),
        (180, 104, 68),
        (180, 126, 46),
        (180, 92, 80),
        (180, 138, 34),
    ]


def test_validate_plan_flags_short_greens_and_out_of_range_cycle():
    base = _free_plan()
    assert validate_plan(base, config) == []

    # One green below MIN_GREEN_S = 7 s.
    short_green = replace(
        base,
        phases=[
            TimingPhase(name="NS", green_s=config.MIN_GREEN_S - 1),
            TimingPhase(name="EW", green_s=14),
        ],
    )
    errors = validate_plan(short_green, config)
    assert len(errors) == 1
    assert "NS green 6 s" in errors[0]
    assert "below" in errors[0]

    # Cycle above MAX_CYCLE_S = 240 (and below MIN_CYCLE_S = 45).
    too_long = replace(base, cycle_s=config.MAX_CYCLE_S + 1)
    assert "outside the allowed" in validate_plan(too_long, config)[0]
    too_short = replace(base, cycle_s=config.MIN_CYCLE_S - 1)
    assert "outside the allowed" in validate_plan(too_short, config)[0]


# --- K single-approach phases (addendum P.4) -------------------------------


def test_k_phase_grid_scales_the_first_phase_and_keeps_the_rest_proportional():
    # Operator 180 s, 4 single-approach phases: L = 4 * 4 = 16 s, G = 164 s.
    # Webster greens from y = [.36, .24, .20, .10] (Y = .90):
    #   g = round(164 * y_i / .90) -> 66, 44, 36, 18 (66 + 44 + 36 + 18 = 164).
    base = webster_phases(
        [0.36, 0.24, 0.20, 0.10],
        config,
        fixed_cycle_s=180,
        names=["Northbound", "Eastbound", "Southbound", "Westbound"],
    )
    assert [phase.green_s for phase in base.phases] == [66, 44, 36, 18]

    candidates = generate_candidates(base, config, config.MAX_CANDIDATES)

    # One operator cycle (never varied) * five split factors, base first.
    assert len(candidates) == 5
    assert {plan.cycle_s for plan in candidates} == {180}
    assert candidates[0] == base
    for plan in candidates:
        assert validate_plan(plan, config) == []
        # The template's names and order, never re-derived from the junction.
        assert [phase.name for phase in plan.phases] == [
            "Northbound",
            "Eastbound",
            "Southbound",
            "Westbound",
        ]
        # Greens + L = the operator's cycle: never changed.
        assert sum(phase.green_s for phase in plan.phases) + 16 == 180

    # s = 0.8 squeezes the first phase's 66 s share; s = 1.2 stretches it.
    squeezed = min(candidates, key=lambda plan: plan.phases[0].green_s)
    stretched = max(candidates, key=lambda plan: plan.phases[0].green_s)
    assert squeezed.phases[0].green_s < 66 < stretched.phases[0].green_s
    # The other phases keep their proportions to each other (44 : 36 : 18).
    for plan in (squeezed, stretched):
        others = [phase.green_s for phase in plan.phases[1:]]
        assert others[0] > others[1] > others[2]


def test_candidates_keep_each_phases_name_and_movements():
    # A 3-phase template carrying movements, as the optimizer (P.4) builds it:
    # 30 + 20 + 10 + 3 * (3 + 1) = 72 s.
    template = TimingPlan(
        cycle_s=72,
        cycle_source="operator",
        yellow_s=config.YELLOW_S,
        all_red_s=config.ALL_RED_S,
        phases=[
            TimingPhase("Northbound", 30, movements=[["201", "-203"]]),
            TimingPhase("Eastbound", 20, movements=[["202", "-204"]]),
            TimingPhase("Southbound", 10, movements=[["203", "-201"]]),
        ],
        min_green_s=config.MIN_GREEN_S,
        max_cycle_s=config.MAX_CYCLE_S,
    )
    candidates = generate_candidates(template, config, config.MAX_CANDIDATES)

    assert candidates
    for plan in candidates:
        assert [(phase.name, phase.movements) for phase in plan.phases] == [
            ("Northbound", [["201", "-203"]]),
            ("Eastbound", [["202", "-204"]]),
            ("Southbound", [["203", "-201"]]),
        ]
        assert sum(phase.green_s for phase in plan.phases) + 12 == 72


def test_k_phase_cycle_floor_is_never_swept_below():
    # Five single-approach phases need >= 5 * (10 + 3 + 1) = 70 s with the
    # default 10 s hold; Webster's free cycle is floored to 70 s (P.2), so the
    # sweep can never go below it: C_w = 70 -> 50 and 60 clamp to the floor 70,
    # leaving {70, 80, 90}.
    base = webster_phases([0.001] * 5, config)
    assert base.cycle_s == 70

    candidates = generate_candidates(base, config, config.MAX_CANDIDATES)
    assert {plan.cycle_s for plan in candidates} == {70, 80, 90}
    assert min(plan.cycle_s for plan in candidates) == 70

    # validate_plan names the floor: a 5-phase plan at 50 s is inside the
    # MIN_CYCLE_S..MAX_CYCLE_S range but too short for five holds + clearances.
    too_short = replace(base, cycle_s=50)
    errors = validate_plan(too_short, config)
    assert len(errors) == 1
    assert "single-approach phases" in errors[0]
    assert "at least 70 s" in errors[0]
