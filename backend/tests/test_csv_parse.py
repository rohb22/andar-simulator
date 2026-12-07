"""Strict counts-CSV parser tests: both schemas, every error code, lane rows.

The two committed fixtures are asserted with exact totals because later Phase 2
tasks (expansion, period flows, GEH) depend on those numbers.
"""

from pathlib import Path

from app.demand.csv_parse import parse_counts, parse_counts_file

FIXTURES = Path(__file__).resolve().parent / "fixtures"
FULL_HEADER = "intersection_id,approach,turn,time_start,time_end,vehicle_class,count\n"

# 07:00 / 08:00 / 17:00 / 18:00 in seconds since midnight.
T_07 = 7 * 3600
T_08 = 8 * 3600
T_17 = 17 * 3600
T_18 = 18 * 3600
T_23 = 23 * 3600
T_24 = 24 * 3600


def full(*rows: str) -> str:
    """A well-formed full-format CSV with the given data rows."""
    return FULL_HEADER + "".join(row + "\n" for row in rows)


def codes(result) -> list[str]:
    return [error.code for error in result.errors]


# ---------------------------------------------------------------------------
# Full format
# ---------------------------------------------------------------------------


def test_full_valid_parses_rows_seconds_and_classes():
    result = parse_counts(
        full(
            "fx,N,T,07:00,08:00,car,150",
            "fx,N,T,07:00,08:00,motorcycle,50",
            "fx,E,L,07:00,08:00,car,20",
        )
    )

    assert result.ok is True
    assert result.errors == []
    assert result.format == "full"
    assert result.intersection_id == "fx"
    assert len(result.rows) == 3
    assert result.notes == []

    first = result.rows[0]
    assert (first.intersection_id, first.approach, first.turn) == ("fx", "N", "T")
    assert (first.time_start_s, first.time_end_s) == (T_07, T_08)
    assert (first.vehicle_class, first.count) == ("car", 150)
    assert result.classes_present == ["car", "motorcycle"]


def test_full_time_end_may_be_24_00():
    result = parse_counts(full("fx,N,T,23:00,24:00,car,5"))

    assert result.ok is True
    assert result.rows[0].time_end_s == T_24  # 86400 = end of day


def test_full_missing_column_lists_accepted_schemas():
    result = parse_counts(
        "intersection_id,approach,turn,time_start,time_end,count\n"
        "fx,N,T,07:00,08:00,150\n"
    )

    assert result.ok is False
    assert codes(result) == ["CSV_MISSING_COLUMNS"]
    # The message must tell the user what IS accepted.
    assert "full:" in result.errors[0].message
    assert "simple_approach:" in result.errors[0].message
    assert "simple_intersection:" in result.errors[0].message
    assert result.format is None


def test_full_extra_column_is_a_missing_columns_error():
    result = parse_counts(
        FULL_HEADER.replace("\n", ",note\n") + "fx,N,T,07:00,08:00,car,150,hello\n"
    )

    assert codes(result) == ["CSV_MISSING_COLUMNS"]
    assert "unrecognised column(s)" in result.errors[0].message
    assert "'note'" in result.errors[0].message


def test_full_bad_time():
    result = parse_counts(full("fx,N,T,7am,08:00,car,150"))

    assert result.ok is False
    assert codes(result) == ["CSV_BAD_TIME"]
    assert result.errors[0].row == 2


def test_full_bad_time_range():
    result = parse_counts(full("fx,N,T,08:00,07:00,car,150"))

    assert codes(result) == ["CSV_BAD_TIME_RANGE"]


def test_full_negative_count_and_non_integer_count():
    result = parse_counts(
        full(
            "fx,N,T,07:00,08:00,car,-5",
            "fx,S,T,07:00,08:00,car,12.5",
        )
    )

    assert result.ok is False
    assert codes(result) == ["CSV_BAD_COUNT", "CSV_BAD_COUNT"]
    assert [error.row for error in result.errors] == [2, 3]


def test_full_unknown_class_lists_the_eight_ids():
    result = parse_counts(full("fx,N,T,07:00,08:00,bicycle,10"))

    assert codes(result) == ["CSV_UNKNOWN_CLASS"]
    message = result.errors[0].message
    for class_id in ("car", "suv", "jeepney", "bus", "truck", "motorcycle", "tricycle", "ebike"):
        assert class_id in message


def test_full_bad_turn():
    result = parse_counts(full("fx,N,U,07:00,08:00,car,10"))

    assert codes(result) == ["CSV_BAD_TURN"]
    assert "L, T, R" in result.errors[0].message


def test_full_multiple_intersections():
    result = parse_counts(
        full(
            "fx,N,T,07:00,08:00,car,10",
            "gx,S,T,07:00,08:00,car,20",
        )
    )

    assert codes(result) == ["CSV_MULTIPLE_INTERSECTIONS"]
    assert result.intersection_id is None
    assert "'fx'" in result.errors[0].message and "'gx'" in result.errors[0].message


def test_full_partial_window_overlap():
    result = parse_counts(
        full(
            "fx,N,T,07:00,08:00,car,150",
            "fx,N,T,07:30,08:30,car,50",
        )
    )

    assert result.ok is False
    assert codes(result) == ["CSV_OVERLAP"]
    assert result.errors[0].row == 3  # offending row is named


def test_full_keeps_strict_overlap_even_for_identical_windows():
    # Lane-row summing is a SIMPLE-format rule only (Task 2.1 step 1).
    result = parse_counts(
        full(
            "fx,N,T,07:00,08:00,car,150",
            "fx,N,T,07:00,08:00,car,50",
        )
    )

    assert codes(result) == ["CSV_OVERLAP"]


def test_full_collects_all_errors_not_just_the_first():
    result = parse_counts(
        full(
            "fx,N,T,07:00,08:00,car,-5",
            "fx,S,T,seven,08:00,car,20",
        )
    )

    assert result.ok is False
    assert codes(result) == ["CSV_BAD_COUNT", "CSV_BAD_TIME"]


def test_full_empty_identifiers_are_rejected():
    missing_intersection = parse_counts(full(",N,T,07:00,08:00,car,10"))
    missing_approach = parse_counts(full("fx,,T,07:00,08:00,car,10"))

    assert codes(missing_intersection) == ["CSV_EMPTY_INTERSECTION"]
    assert codes(missing_approach) == ["CSV_EMPTY_APPROACH"]


# ---------------------------------------------------------------------------
# Empty input
# ---------------------------------------------------------------------------


def test_empty_input():
    for text in ("", "   \n\n"):
        result = parse_counts(text)
        assert result.ok is False
        assert codes(result) == ["CSV_EMPTY"]
        assert result.format is None


def test_header_without_rows_is_empty():
    result = parse_counts("time_start,time_end,count\n")

    assert codes(result) == ["CSV_EMPTY"]
    assert result.format == "simple_intersection"


# ---------------------------------------------------------------------------
# Simple formats
# ---------------------------------------------------------------------------


def test_simple_intersection_fixture_totals():
    result = parse_counts_file(FIXTURES / "demand_simple.csv")

    assert result.ok is True
    assert result.errors == []
    assert result.format == "simple_intersection"
    assert result.intersection_id is None
    assert result.classes_present == ["car"]

    assert len(result.rows) == 7
    assert sum(row.count for row in result.rows) == 1740
    assert [row.count for row in result.rows] == [300, 300, 180, 180, 360, 360, 60]

    first = result.rows[0]
    assert (first.approach, first.turn, first.vehicle_class) == (None, None, "car")
    assert (first.time_start_s, first.time_end_s) == (T_07, T_08)


def test_simple_approach_fixture_totals():
    result = parse_counts_file(FIXTURES / "demand_simple_approach.csv")

    assert result.ok is True
    assert result.format == "simple_approach"
    assert result.intersection_id is None
    assert result.classes_present == ["car"]
    assert len(result.rows) == 8
    assert sum(row.count for row in result.rows) == 2240

    per_approach: dict[str, int] = {}
    for row in result.rows:
        assert row.approach is not None
        assert row.turn is None
        per_approach[row.approach] = per_approach.get(row.approach, 0) + row.count
    # 07:00 bin: 300+280+220+220 = 1020; 17:00 bin: 360+340+260+260 = 1220.
    assert per_approach == {"N": 660, "S": 620, "E": 480, "W": 480}

    assert (result.rows[0].time_start_s, result.rows[0].time_end_s) == (T_07, T_08)
    assert (result.rows[4].time_start_s, result.rows[4].time_end_s) == (T_17, T_18)


def test_simple_adjacent_bins_do_not_overlap():
    result = parse_counts(
        "time_start,time_end,approach,count\n"
        "07:00,08:00,N,300\n"
        "08:00,09:00,N,200\n"
    )

    assert result.ok is True
    assert [row.count for row in result.rows] == [300, 200]


def test_simple_time_end_24_00_accepted():
    result = parse_counts("time_start,time_end,count\n23:00,24:00,50\n")

    assert result.ok is True
    assert (result.rows[0].time_start_s, result.rows[0].time_end_s) == (T_23, T_24)


def test_simple_time_start_cannot_be_24_00():
    result = parse_counts("time_start,time_end,count\n24:00,24:30,50\n")

    # BOTH cells are invalid 24:xx values (end-of-day is only allowed as
    # exactly 24:00, and only in time_end), so both are reported.
    assert codes(result) == ["CSV_BAD_TIME", "CSV_BAD_TIME"]
    assert "time_start may not be 24:00" in result.errors[0].message


def test_garbage_header_is_missing_columns():
    result = parse_counts("foo,bar,baz\n1,2,3\n")

    assert result.ok is False
    assert codes(result) == ["CSV_MISSING_COLUMNS"]
    assert result.format is None
    assert "simple_intersection" in result.errors[0].message


def test_simple_partial_overlap_is_an_error():
    result = parse_counts(
        "time_start,time_end,approach,count\n"
        "07:00,08:00,N,300\n"
        "07:30,08:30,N,100\n"
    )

    assert result.ok is False
    assert codes(result) == ["CSV_OVERLAP"]
    assert result.errors[0].row == 3
    assert len(result.rows) == 1 and result.rows[0].count == 300


def test_simple_blank_approach():
    result = parse_counts(
        "time_start,time_end,approach,count\n"
        "07:00,08:00,,300\n"
    )

    assert result.ok is False
    assert codes(result) == ["CSV_EMPTY_APPROACH"]
    assert result.errors[0].row == 2


def test_simple_duplicate_lane_rows_are_summed():
    # Real per-lane/per-detector upload: two N rows over the same exact window.
    result = parse_counts(
        "time_start,time_end,lane,count\n"
        "07:00,08:00,N,300\n"
        "07:00,08:00,N,100\n"
    )

    assert result.ok is True
    assert len(result.rows) == 1
    assert result.rows[0].approach == "N"
    assert result.rows[0].count == 400
    assert any("lane rows summed" in note and "400" in note for note in result.notes)


def test_simple_duplicate_lane_rows_sum_for_intersection_total_too():
    result = parse_counts(
        "time_start,time_end,count\n"
        "07:00,08:00,300\n"
        "07:00,08:00,120\n"
    )

    assert result.ok is True
    assert len(result.rows) == 1
    assert result.rows[0].count == 420


def test_header_aliases_resolve_and_are_recorded_in_notes():
    result = parse_counts(
        "start,to,vehicles\n"
        "07:00,08:00,300\n"
        "08:00,09:00,200\n"
    )

    assert result.ok is True
    assert result.format == "simple_intersection"
    assert sum(row.count for row in result.rows) == 500

    notes = " | ".join(result.notes)
    assert "'start' read as 'time_start'" in notes
    assert "'to' read as 'time_end'" in notes
    assert "'vehicles' read as 'count'" in notes


def test_header_order_is_irrelevant():
    result = parse_counts("count,time_start,time_end\n300,07:00,08:00\n")

    assert result.ok is True
    assert result.format == "simple_intersection"
    assert (result.rows[0].time_start_s, result.rows[0].time_end_s) == (T_07, T_08)


def test_simple_location_column_is_informational_only():
    result = parse_counts(
        "time_start,time_end,approach,count,camera\n"
        "07:00,08:00,N,300,CAM-1\n"
    )

    assert result.ok is True
    assert result.rows[0].count == 300
    notes = " | ".join(result.notes)
    assert "'camera' read as 'location'" in notes
    assert "informational only" in notes


def test_simple_unknown_extra_column_is_ignored_with_a_note():
    result = parse_counts(
        "time_start,time_end,count,remarks\n"
        "07:00,08:00,300,field sheet 4\n"
    )

    assert result.ok is True
    assert result.rows[0].count == 300
    assert any("'remarks' ignored" in note for note in result.notes)
