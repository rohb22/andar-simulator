"""Tests for the bounded candidate grid (docs/tasks/phase-2.md Task 2.7).

The worked Webster examples from Task 2.6 are reused: the free-cycle plan is
51 s with NS 29 / EW 14 (lost time L = 51 - 43 = 8 s, base NS share
29/43 = 0.6744), the operator plan is 180 s with NS 115 / EW 57 (L = 8 s,
base share 115/172 = 0.6686). Every expected number below is hand-computed in a
comment so a formula change cannot pass silently.
"""

from dataclasses import replace

from app import config
from app.optimize.candidates import generate_candidates, validate_plan
from app.optimize.webster import TimingPhase, webster_two_phase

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
        greens = {phase.street: phase.green_s for phase in plan.phases}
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
        greens = {phase.street: phase.green_s for phase in plan.phases}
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
        greens = {phase.street: phase.green_s for phase in plan.phases}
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
            TimingPhase(street="NS", green_s=config.MIN_GREEN_S - 1),
            TimingPhase(street="EW", green_s=14),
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
