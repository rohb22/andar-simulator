"""Counts storage and period assignment tests (Phase 2 Task 2.2).

The fixtures' exact numbers are asserted because the downstream optimizer and
GEH check depend on them: a silent change in which bins a period owns would
skew every rate built from these counts.
"""

import json
from pathlib import Path

import pytest

from app.demand import store
from app.demand.csv_parse import CountsResult, parse_counts, parse_counts_file
from app.demand.store import (
    load_counts,
    period_for_bin,
    period_summary,
    save_counts,
    unassigned_bins,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
FULL_HEADER = "intersection_id,approach,turn,time_start,time_end,vehicle_class,count\n"

T_05 = 5 * 3600
T_07 = 7 * 3600
T_08 = 8 * 3600
T_09 = 9 * 3600
T_22 = 22 * 3600
T_23 = 23 * 3600


def by_id(periods) -> dict:
    return {period.period_id: period for period in periods}


def empty_counts() -> CountsResult:
    """A valid upload with zero rows (what an empty-but-parsed result looks like)."""
    return CountsResult(
        ok=True,
        errors=[],
        intersection_id=None,
        format="simple_intersection",
        rows=[],
        classes_present=[],
        notes=[],
    )


# ---------------------------------------------------------------------------
# Period assignment
# ---------------------------------------------------------------------------


def test_two_am_bins_cover_120_minutes_and_sum_vehicles():
    counts = parse_counts_file(FIXTURES / "demand_simple.csv")
    periods = by_id(period_summary(counts))

    am = periods["am_peak"]
    assert am.status == "complete"
    assert am.covered_minutes == 120  # 07:00-08:00 + 08:00-09:00
    assert am.covered_seconds == 120 * 60
    assert am.total_vehicles == 600  # 300 + 300
    assert am.bins == 2
    assert am.bin_windows == ["07:00-08:00", "08:00-09:00"]
    assert am.assumed_zero == []  # simple rows carry no movement detail
    assert am.window == "07:00-09:00"


def test_simple_fixture_period_totals():
    counts = parse_counts_file(FIXTURES / "demand_simple.csv")
    periods = by_id(period_summary(counts))

    # Fixture: 07/08 bins 300+300, 12/13 bins 180+180, 17/18 bins 360+360,
    # 22:00-23:00 60. All four periods are covered, none overlaps another.
    assert [p.period_id for p in period_summary(counts)] == [
        "am_peak",
        "midday",
        "pm_peak",
        "night",
    ]
    assert [
        (pid, p.status, p.covered_minutes, p.total_vehicles)
        for pid, p in periods.items()
    ] == [
        ("am_peak", "complete", 120, 600),
        ("midday", "complete", 120, 360),
        ("pm_peak", "complete", 120, 720),
        ("night", "complete", 60, 60),
    ]
    assert sum(p.total_vehicles for p in periods.values()) == 1740
    assert unassigned_bins(counts) == []


def test_night_period_wraps_midnight():
    # 23:00-24:00 and 05:00-06:00 both belong to night [22:00,24:00) U [00:00,06:00).
    counts = parse_counts(
        "time_start,time_end,count\n"
        "23:00,24:00,40\n"
        "05:00,06:00,20\n"
    )
    periods = by_id(period_summary(counts))

    night = periods["night"]
    assert night.status == "complete"
    assert night.covered_minutes == 120
    assert night.total_vehicles == 60
    assert night.bin_windows == ["23:00-24:00", "05:00-06:00"]
    assert all(
        p.status == "no_data" for pid, p in periods.items() if pid != "night"
    )


def test_bin_outside_every_period_is_reported_not_dropped():
    # 09:30-10:30 sits between AM (ends 09:00) and midday (starts 11:00).
    counts = parse_counts(
        "time_start,time_end,count\n"
        "07:00,08:00,300\n"
        "09:30,10:30,50\n"
    )
    periods = by_id(period_summary(counts))

    assert periods["am_peak"].total_vehicles == 300
    assert periods["midday"].status == "no_data"

    unassigned = unassigned_bins(counts)
    assert len(unassigned) == 1
    bin_ = unassigned[0]
    assert (bin_.window, bin_.minutes, bin_.rows, bin_.total_vehicles) == (
        "09:30-10:30",
        60,
        1,
        50,
    )
    # The unassigned bin is NOT folded into any period total.
    assert sum(p.total_vehicles for p in periods.values()) == 300


def test_empty_counts_marks_every_period_no_data():
    periods = period_summary(empty_counts())

    assert [p.period_id for p in periods] == ["am_peak", "midday", "pm_peak", "night"]
    assert all(p.status == "no_data" for p in periods)
    assert all(p.covered_minutes == 0 and p.total_vehicles == 0 for p in periods)
    assert all(p.bins == 0 and p.bin_windows == [] for p in periods)
    assert unassigned_bins(empty_counts()) == []


def test_period_requires_more_than_half_of_the_bin():
    # 08:20-09:20: 40 of 60 minutes inside AM -> assigned.
    assert period_for_bin(T_08 + 20 * 60, T_09 + 20 * 60) == "am_peak"
    # 08:30-09:30: exactly 30 of 60 minutes (50 %) -> not assigned.
    assert period_for_bin(T_08 + 30 * 60, T_09 + 30 * 60) is None
    # 21:00-23:00: exactly 60 of 120 minutes (50 %) -> not assigned.
    assert period_for_bin(21 * 3600, T_23) is None
    # 23:00-24:00: wholly inside the wrapping night window -> assigned.
    assert period_for_bin(T_23, 24 * 3600) == "night"


def test_exact_tie_goes_to_the_earlier_period(monkeypatch):
    # The committed PERIODS do not overlap, so the tie rule is exercised with
    # two overlapping windows: 08:00-09:00 is 100 % inside both -> earlier wins.
    monkeypatch.setattr(
        store,
        "PERIODS",
        [
            ("first", "First", "07:00", "09:00"),
            ("second", "Second", "08:00", "10:00"),
        ],
    )

    assert store.period_for_bin(T_08, T_09) == "first"


# ---------------------------------------------------------------------------
# Assumed-zero gap policy (full format only)
# ---------------------------------------------------------------------------


def test_assumed_zero_lists_missing_movements_inside_covered_bins():
    # Two adjacent midday bins: N/T/car is counted in the first, N/L/car in the
    # second, so each bin has one movement with no data -> read as zero.
    counts = parse_counts(
        FULL_HEADER
        + "fx,N,T,11:00,12:00,car,100\n"
        + "fx,N,L,12:00,13:00,car,20\n"
    )
    assert counts.ok is True

    midday = by_id(period_summary(counts))["midday"]
    assert midday.status == "complete"
    assert midday.covered_minutes == 120
    assert midday.total_vehicles == 120
    assert "N/L/car" in midday.assumed_zero
    assert "N/T/car" in midday.assumed_zero
    assert midday.assumed_zero == ["N/L/car", "N/T/car"]
    # No gap is invented outside the data: only these two movements exist.
    assert len(midday.assumed_zero) == 2


def test_simple_format_skips_assumed_zero():
    # Simple rows have turn=None; their turn/class gaps belong to the expansion
    # engine (Task 2.3), so the store must not report movement gaps for them.
    counts = parse_counts_file(FIXTURES / "demand_simple_approach.csv")

    periods = period_summary(counts)
    assert all(period.assumed_zero == [] for period in periods)
    assert by_id(periods)["am_peak"].total_vehicles == 1020  # 300+280+220+220


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------


def test_save_simple_intersection_persists_format(tmp_path):
    text = (FIXTURES / "demand_simple.csv").read_text(encoding="utf-8")

    counts = save_counts(tmp_path, text)

    assert counts.ok is True
    demand = tmp_path / "demand"
    assert (demand / "counts.csv").read_text(encoding="utf-8") == text

    payload = json.loads((demand / "counts.json").read_text(encoding="utf-8"))
    assert payload["format"] == "simple_intersection"
    assert len(payload["rows"]) == 7
    # Rows are plain JSON dicts, exactly the CountsRow fields.
    assert payload["rows"][0] == {
        "intersection_id": None,
        "approach": None,
        "turn": None,
        "time_start_s": T_07,
        "time_end_s": T_08,
        "vehicle_class": "car",
        "count": 300,
    }
    assert sorted(payload) == [
        "classes_present",
        "format",
        "intersection_id",
        "notes",
        "rows",
    ]

    loaded = load_counts(tmp_path)
    assert loaded is not None
    assert loaded.ok is True
    assert loaded.format == "simple_intersection"
    assert sum(row.count for row in loaded.rows) == 1740


def test_save_and_load_full_format_roundtrip(tmp_path):
    text = (
        FULL_HEADER
        + "fx,N,T,07:00,08:00,car,150\n"
        + "fx,N,L,07:00,08:00,car,20\n"
        + "fx,S,T,07:00,08:00,motorcycle,40\n"
    )

    counts = save_counts(tmp_path, text)
    loaded = load_counts(tmp_path)

    assert counts.ok is True and loaded is not None
    assert loaded.format == "full"
    assert loaded.intersection_id == "fx"
    assert loaded.classes_present == ["car", "motorcycle"]
    assert loaded.errors == []
    assert [(row.approach, row.turn, row.vehicle_class, row.count) for row in loaded.rows] == [
        ("N", "T", "car", 150),
        ("N", "L", "car", 20),
        ("S", "T", "motorcycle", 40),
    ]


def test_invalid_upload_writes_nothing(tmp_path):
    result = save_counts(tmp_path, "time_start,time_end,count\n7am,08:00,300\n")

    assert result.ok is False
    assert [error.code for error in result.errors] == ["CSV_BAD_TIME"]
    assert not (tmp_path / "demand").exists()
    assert load_counts(tmp_path) is None


def test_summary_refuses_a_failed_parse():
    bad = parse_counts("time_start,time_end,count\n7am,08:00,300\n")

    with pytest.raises(ValueError, match="failed validation"):
        period_summary(bad)
