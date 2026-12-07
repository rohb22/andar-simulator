"""Demand expansion tests (Phase 2 Task 2.3).

The property that matters most is **sum preservation**: expansion must never
create or destroy a vehicle. The exact per-movement numbers are asserted too,
because a silent change in the split would skew every rate the optimizer builds
from the expanded rows.
"""

from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

import pytest

from app.config import ASSUMED_TURN_SPLIT, PH_MIX_GUESS
from app.demand.csv_parse import parse_counts, parse_counts_file
from app.demand.expand import expand_counts, largest_remainder

FIXTURES = Path(__file__).resolve().parent / "fixtures"
APPROACHES = ["N", "S", "E", "W"]

# The movements that actually exist at the T fixture's junction (`"1"` in
# `t_junction.osm.xml`, a priority junction): the north stem has no through
# turn, the east approach has no left turn, the west approach has no right turn.
T_APPROACHES = ["N", "E", "W"]
T_TURNS = {"N": {"L", "R"}, "E": {"T", "R"}, "W": {"T", "L"}}

FULL_HEADER = (
    "intersection_id,approach,turn,time_start,time_end,vehicle_class,count\n"
)

T_07 = 7 * 3600
T_08 = 8 * 3600
T_17 = 17 * 3600
T_18 = 18 * 3600


def veh_per_window(rows) -> dict[tuple[int, int], int]:
    """Total vehicles per exact time window."""
    totals: dict[tuple[int, int], int] = defaultdict(int)
    for row in rows:
        totals[(row.time_start_s, row.time_end_s)] += row.count
    return dict(totals)


# ---------------------------------------------------------------------------
# largest_remainder
# ---------------------------------------------------------------------------


def test_largest_remainder_tie_is_deterministic():
    # 1 * 0.5 = 0.5 for both keys: equal remainders -> the earlier key in the
    # dict wins, so "a" gets the vehicle. Insertion order, not hash order.
    assert largest_remainder(1, {"a": 0.5, "b": 0.5}) == {"a": 1, "b": 0}
    # Same weights, other declaration order: the other key wins.
    assert largest_remainder(1, {"b": 0.5, "a": 0.5}) == {"b": 1, "a": 0}
    # Repeated calls are identical (no set/hash iteration in the tie rule).
    for _ in range(5):
        assert largest_remainder(1, {"a": 0.5, "b": 0.5}) == {"a": 1, "b": 0}


def test_largest_remainder_conserves_the_total_exactly():
    # 300 * 0.70 = 210, 300 * 0.15 = 45, 300 * 0.15 = 45. Exact decimals mean
    # the quota is exactly 210, not 209.999... floored to 209.
    assert largest_remainder(300, ASSUMED_TURN_SPLIT) == {"T": 210, "R": 45, "L": 45}
    assert sum(largest_remainder(1740, ASSUMED_TURN_SPLIT).values()) == 1740

    # A total that cannot split evenly: 10 across three equal weights.
    # Quotas are 10/3 each -> floors 3+3+3 = 9, one leftover to the first key.
    assert largest_remainder(10, {"a": 1.0, "b": 1.0, "c": 1.0}) == {
        "a": 4,
        "b": 3,
        "c": 3,
    }
    # Zero vehicles allocate zero everywhere, without dividing by anything.
    assert largest_remainder(0, {"a": 0.0}) == {"a": 0}

    with pytest.raises(ValueError):
        largest_remainder(-1, {"a": 1.0})
    with pytest.raises(ValueError):
        largest_remainder(5, {"a": -1.0})
    with pytest.raises(ValueError):
        largest_remainder(5, {"a": 0.0})


# ---------------------------------------------------------------------------
# The two simple fixtures: sum preservation and labeled assumptions
# ---------------------------------------------------------------------------


def test_intersection_fixture_expands_with_sum_preserved():
    counts = parse_counts_file(FIXTURES / "demand_simple.csv")
    expanded = expand_counts(counts, APPROACHES)

    assert expanded.format == "simple_intersection"
    assert sum(row.count for row in counts.rows) == 1740
    assert sum(row.count for row in expanded.rows) == 1740  # key invariant

    assert [a.kind for a in expanded.assumptions] == [
        "approach_split",
        "turn_split",
        "class_all_car",
    ]
    approach_split, turn_split, class_all_car = expanded.assumptions
    assert asdict(approach_split) == {
        "kind": "approach_split",
        "detail": "no approach column in data — totals split evenly across approaches",
        "editable": False,
        "values": None,
    }
    assert turn_split.kind == "turn_split"
    assert turn_split.editable is True
    assert turn_split.values == ASSUMED_TURN_SPLIT
    assert class_all_car.kind == "class_all_car"
    assert class_all_car.editable is False
    assert class_all_car.values is None

    # Generated rows are valid full-format movements with no intersection id.
    assert {row.approach for row in expanded.rows} == set(APPROACHES)
    assert {row.turn for row in expanded.rows} == {"L", "T", "R"}
    assert {row.vehicle_class for row in expanded.rows} == {"car"}
    assert all(row.intersection_id is None for row in expanded.rows)

    # Each bin's total is unaffected by the even split...
    assert veh_per_window(expanded.rows) == veh_per_window(counts.rows)
    # ...and 300 vehicles / 4 approaches = 75 each, then 75 -> 53 T / 11 R / 11 L
    # (75*0.70 = 52.5 -> leftover to T; 75*0.15 = 11.25 each -> 11 + 11).
    first_bin = [row for row in expanded.rows if row.time_start_s == T_07]
    per_approach: dict[str, int] = defaultdict(int)
    for row in first_bin:
        per_approach[row.approach] += row.count
    assert per_approach == {"N": 75, "S": 75, "E": 75, "W": 75}
    assert {
        (row.approach, row.turn, row.count)
        for row in first_bin
        if row.approach == "N"
    } == {("N", "T", 53), ("N", "R", 11), ("N", "L", 11)}


def test_approach_fixture_expands_with_sum_preserved():
    counts = parse_counts_file(FIXTURES / "demand_simple_approach.csv")
    expanded = expand_counts(counts, APPROACHES)

    assert expanded.format == "simple_approach"
    assert sum(row.count for row in counts.rows) == 2240  # 1020 AM + 1220 PM
    assert sum(row.count for row in expanded.rows) == 2240  # key invariant

    # No approach_split: the data already names its approaches.
    assert [a.kind for a in expanded.assumptions] == ["turn_split", "class_all_car"]
    assert expanded.assumptions[0].values == ASSUMED_TURN_SPLIT
    assert expanded.assumptions[0].editable is True

    assert {row.approach for row in expanded.rows} == set(APPROACHES)
    assert {row.turn for row in expanded.rows} == {"L", "T", "R"}
    assert veh_per_window(expanded.rows) == veh_per_window(counts.rows)

    # 300 vehicles on approach N in 07:00-08:00 -> 210 T / 45 R / 45 L.
    assert {
        (row.turn, row.count)
        for row in expanded.rows
        if row.time_start_s == T_07 and row.approach == "N"
    } == {("T", 210), ("R", 45), ("L", 45)}


# ---------------------------------------------------------------------------
# T-junction movements (addendum T.1): split only across existing movements
# ---------------------------------------------------------------------------


def test_t_junction_splits_only_across_existing_movements():
    # One 300-vehicle bin on each of the T's three approaches.
    counts = parse_counts(
        "time_start,time_end,approach,count\n"
        "07:00,08:00,N,300\n"
        "07:00,08:00,E,300\n"
        "07:00,08:00,W,300\n"
    )
    expanded = expand_counts(counts, T_APPROACHES, available_turns=T_TURNS)

    # Hand math, requested 70/15/15 restricted to the movements that exist:
    #   N (stem, no through): {L: 0.15, R: 0.15} -> equal -> 300 = 150 L + 150 R
    #   E (no left):          {T: 0.70, R: 0.15} -> 0.70/0.85 and 0.15/0.85
    #                         300*0.70/0.85 = 247.0588 -> 247, 300*0.15/0.85 =
    #                         52.9412 -> 52, leftover 1 to R (larger remainder)
    #                         => 247 T + 53 R
    #   W (no right): symmetric to E => 247 T + 53 L
    assert sorted((row.approach, row.turn, row.count) for row in expanded.rows) == [
        ("E", "R", 53),
        ("E", "T", 247),
        ("N", "L", 150),
        ("N", "R", 150),
        ("W", "L", 53),
        ("W", "T", 247),
    ]
    assert sum(row.count for row in expanded.rows) == 900  # totals preserved

    # No fabricated movement: the stem has no T rows, E no L, W no R.
    assert {row.turn for row in expanded.rows if row.approach == "N"} == {"L", "R"}
    assert {row.turn for row in expanded.rows if row.approach == "E"} == {"T", "R"}
    assert {row.turn for row in expanded.rows if row.approach == "W"} == {"T", "L"}

    # The requested uniform split stays (the demand page's editable inputs use
    # it) and the restriction is reported next to it.
    assert [a.kind for a in expanded.assumptions] == [
        "turn_split",
        "turn_split_adjusted",
        "class_all_car",
    ]
    uniform, adjusted = expanded.assumptions[:2]
    assert uniform.values == ASSUMED_TURN_SPLIT
    assert uniform.editable is True
    assert adjusted.editable is False  # geometry, not a user choice
    assert adjusted.values is not None
    assert adjusted.values["N"] == {"L": 0.5, "R": 0.5}
    assert adjusted.values["E"]["T"] == pytest.approx(0.70 / 0.85)
    assert adjusted.values["E"]["R"] == pytest.approx(0.15 / 0.85)
    assert adjusted.values["W"]["T"] == pytest.approx(0.70 / 0.85)
    assert adjusted.values["W"]["L"] == pytest.approx(0.15 / 0.85)

    # The detail names the missing movement and the share that moved, in plain
    # language (percent of the *requested* split, not the renormalised one).
    assert (
        "N has no T movement — its 70% share redistributed across L/R"
        in adjusted.detail
    )
    assert (
        "E has no L movement — its 15% share redistributed across T/R"
        in adjusted.detail
    )


def test_four_arm_junction_is_unchanged_by_available_turns():
    # The same network-complete map on the 4-arm fixture: every approach has all
    # three movements, so today's assumption list and numbers must not change.
    counts = parse_counts_file(FIXTURES / "demand_simple.csv")
    all_turns = {label: {"L", "T", "R"} for label in APPROACHES}

    expanded = expand_counts(counts, APPROACHES, available_turns=all_turns)
    unconstrained = expand_counts(counts, APPROACHES)

    assert [a.kind for a in expanded.assumptions] == [
        "approach_split",
        "turn_split",
        "class_all_car",
    ]
    assert expanded.assumptions == unconstrained.assumptions
    assert expanded.rows == unconstrained.rows
    assert sum(row.count for row in expanded.rows) == 1740


def test_missing_movement_with_zero_share_needs_no_adjustment():
    # The split itself says all vehicles go through, and the approach has that
    # through movement: nothing was moved, so no adjustment is claimed.
    counts = parse_counts("time_start,time_end,approach,count\n07:00,08:00,N,100\n")

    expanded = expand_counts(
        counts,
        ["N"],
        turn_split={"T": 1.0, "R": 0.0, "L": 0.0},
        available_turns={"N": {"T"}},
    )

    assert [a.kind for a in expanded.assumptions] == ["turn_split", "class_all_car"]
    assert {(row.turn, row.count) for row in expanded.rows} == {("T", 100)}


# ---------------------------------------------------------------------------
# Overrides and class handling
# ---------------------------------------------------------------------------


def test_turn_split_override_is_honored_and_reported():
    counts = parse_counts(
        "time_start,time_end,approach,count\n07:00,08:00,N,100\n"
    )
    override = {"T": 0.6, "R": 0.3, "L": 0.1}

    expanded = expand_counts(counts, APPROACHES, turn_split=override)

    assert sum(row.count for row in expanded.rows) == 100
    assert {(row.turn, row.count) for row in expanded.rows} == {
        ("T", 60),
        ("R", 30),
        ("L", 10),
    }
    turn_split = next(a for a in expanded.assumptions if a.kind == "turn_split")
    assert turn_split.values == override  # the split actually used is reported
    assert turn_split.editable is True


def test_ph_mix_flag_switches_the_class_assumption():
    counts = parse_counts(
        "time_start,time_end,approach,count\n07:00,08:00,N,1000\n"
    )

    # Default: no class breakdown, so everything is simulated as a car.
    default = expand_counts(counts, APPROACHES)
    assert [a.kind for a in default.assumptions] == ["turn_split", "class_all_car"]
    assert {row.vehicle_class for row in default.rows} == {"car"}
    assert sum(row.count for row in default.rows) == 1000

    # Opt-in: the mix is a GUESS and must be reported as such.
    mixed = expand_counts(counts, APPROACHES, assume_ph_mix=True)
    assert [a.kind for a in mixed.assumptions] == ["turn_split", "class_mix"]
    class_mix = mixed.assumptions[1]
    assert class_mix.editable is True
    assert class_mix.values == PH_MIX_GUESS
    assert "GUESS" in class_mix.detail

    assert sum(row.count for row in mixed.rows) == 1000
    per_class: dict[str, int] = defaultdict(int)
    for row in mixed.rows:
        per_class[row.vehicle_class] += row.count
    assert set(per_class) == set(PH_MIX_GUESS)
    assert per_class["car"] == 400  # 1000 * 0.40, exact on every turn
    # The mix is split per movement (T=700, R=150, L=150), so rounding can move
    # a single vehicle between classes; the total stays exact.
    for vehicle_class, share in PH_MIX_GUESS.items():
        assert abs(per_class[vehicle_class] - 1000 * share) <= 1
    assert sum(per_class.values()) == 1000


# ---------------------------------------------------------------------------
# Full-format passthrough and units
# ---------------------------------------------------------------------------


def test_full_format_passes_through_untouched():
    counts = parse_counts(
        FULL_HEADER
        + "fx,N,T,07:00,08:00,car,150\n"
        + "fx,N,L,07:00,08:00,car,20\n"
        + "fx,S,T,07:00,08:00,motorcycle,40\n"
    )
    assert counts.ok is True

    expanded = expand_counts(counts, APPROACHES)

    assert expanded.format == "full"
    assert expanded.assumptions == []  # nothing was inferred
    assert expanded.rows == counts.rows  # same rows, same order, same counts

    # Units still apply to full data — that is a conversion, not an inference
    # about splits, so only the counts_unit assumption appears.
    converted = expand_counts(counts, APPROACHES, counts_unit="vph")
    assert [a.kind for a in converted.assumptions] == ["counts_unit"]
    assert [row.count for row in converted.rows] == [150, 20, 40]


def test_vph_converts_a_15_minute_bin_to_vehicles():
    # 15-minute bin at 300 veh/h: 300 * 900 / 3600 = 300 / 4 = 75 vehicles.
    counts = parse_counts("time_start,time_end,count\n07:00,07:15,300\n")

    expanded = expand_counts(counts, ["N"], counts_unit="vph")

    assert [a.kind for a in expanded.assumptions] == [
        "counts_unit",
        "approach_split",
        "turn_split",
        "class_all_car",
    ]
    counts_unit = expanded.assumptions[0]
    assert asdict(counts_unit) == {
        "kind": "counts_unit",
        "detail": "counts given as veh/h — converted to vehicles per bin",
        "editable": True,
        "values": {"unit": "vph"},
    }
    assert sum(row.count for row in expanded.rows) == 75
    # 75 -> 53 T / 11 R / 11 L (see the intersection-fixture arithmetic above).
    assert {row.turn: row.count for row in expanded.rows} == {"T": 53, "R": 11, "L": 11}


# ---------------------------------------------------------------------------
# Windows and input validation
# ---------------------------------------------------------------------------


def test_expanded_rows_keep_the_original_time_windows():
    for name, expected in (
        ("demand_simple.csv", {(T_07, T_08), (T_08, T_08 + 3600), (12 * 3600, 13 * 3600),
                               (13 * 3600, 14 * 3600), (T_17, T_18), (T_18, T_18 + 3600),
                               (22 * 3600, 23 * 3600)}),
        ("demand_simple_approach.csv", {(T_07, T_08), (T_17, T_18)}),
    ):
        counts = parse_counts_file(FIXTURES / name)
        expanded = expand_counts(counts, APPROACHES)

        assert {(row.time_start_s, row.time_end_s) for row in expanded.rows} == expected
        # Every generated window exists in the upload: no bin invented or moved.
        assert veh_per_window(expanded.rows) == veh_per_window(counts.rows)


def test_invalid_inputs_are_rejected():
    bad_counts = parse_counts("time_start,time_end,count\n07:00,08:00,-5\n")
    with pytest.raises(ValueError, match="failed validation"):
        expand_counts(bad_counts, APPROACHES)

    good = parse_counts("time_start,time_end,count\n07:00,08:00,300\n")
    with pytest.raises(ValueError, match="counts_unit"):
        expand_counts(good, APPROACHES, counts_unit="pc h")
    with pytest.raises(ValueError, match="at least one available approach"):
        expand_counts(good, [])
    with pytest.raises(ValueError, match="unknown turn"):
        expand_counts(good, APPROACHES, turn_split={"T": 1.0, "U": 0.0})
    with pytest.raises(ValueError, match="non-negative"):
        expand_counts(good, APPROACHES, turn_split={"T": -0.5, "L": 1.5})

    # The movement map is validated too: an unknown turn id is a caller bug,
    # and an approach with none of the assumed movements is a network problem
    # the split cannot paper over (addendum T.1).
    with pytest.raises(ValueError, match="unknown turn"):
        expand_counts(good, APPROACHES, available_turns={"N": {"U"}})
    with pytest.raises(ValueError, match="empty approach label"):
        expand_counts(good, APPROACHES, available_turns={" ": {"T"}})
    with pytest.raises(ValueError, match="has no assumed movement"):
        expand_counts(good, ["N"], available_turns={"N": set()})
