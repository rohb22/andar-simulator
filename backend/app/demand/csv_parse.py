"""Strict parser and validator for counts CSVs (Phase 2 Task 2.1).

Three input schemas are accepted, detected from the header (order-insensitive):

* ``full`` (AGENTS.md §7): ``intersection_id, approach, turn, time_start,
  time_end, vehicle_class, count`` — one row per movement and time bin.
* ``simple_approach``: ``time_start, time_end, approach, count``; an optional
  ``location`` column (detector / camera id) is recorded as a note only.
* ``simple_intersection``: ``time_start, time_end, count``; ``approach`` /
  ``location`` columns are accepted but are informational only.

Why the simple formats are first-class: see the reality note at the top of
docs/tasks/phase-2.md — field data often arrives as totals per bin, with no turn
or class breakdown. This module validates such files strictly; it never invents
the missing dimensions (Task 2.3 does that, with labeled assumptions).

Lane rows (simple formats only): counts may arrive per lane or per detector, so
several rows for the same ``(approach | None, exact window)`` are summed into
one row and reported in ``notes``. Only *partially* overlapping windows
(07:00-08:00 vs 07:30-08:30) are an error. The full format keeps strict overlap
errors, because there a repeated movement row is a counting mistake, not a lane
split.

``time_end`` may be ``24:00`` (end of day = 86400 s); ``time_start`` may not.

Row numbers are 1-based physical CSV lines, so the header is line 1. Every
error found is returned, not just the first — the upload UI shows the whole
list at once.

Two deliberate strictness notes (same intent as AGENTS.md §7 "missing data →
stop and ask"): an empty ``approach`` in either format and an empty
``intersection_id`` in the full format are rejected instead of being silently
carried around without a label. ``CSV_EMPTY_INTERSECTION`` exists only for that
case; the other codes are the ones listed in docs/tasks/phase-2.md Task 2.1.

Header aliases (Task 2.1 step 1) are resolved case-insensitively and recorded in
``CountsResult.notes`` so the UI can show exactly what was interpreted.
"""

import csv
import io
import re
from dataclasses import dataclass
from pathlib import Path

from app.vehicle_params import VEHICLE_TYPES

# Unit conversions, not model parameters (same convention as flows.py).
_SECONDS_PER_HOUR = 3600
_SECONDS_PER_MINUTE = 60
_END_OF_DAY_S = 24 * _SECONDS_PER_HOUR

# The AGENTS.md §7 schema, in its canonical order.
FULL_COLUMNS = (
    "intersection_id",
    "approach",
    "turn",
    "time_start",
    "time_end",
    "vehicle_class",
    "count",
)

# Header aliases for demo-day robustness (Task 2.1 step 1): demo data is
# unseen, so load what they bring and report every interpretation. The full
# format's identity columns are listed too, so one table resolves every header.
HEADER_ALIASES = {
    "intersection_id": "intersection_id",
    "turn": "turn",
    "vehicle_class": "vehicle_class",
    "count": "count",
    "vehicles": "count",
    "volume": "count",
    "cars": "count",
    "time_start": "time_start",
    "start": "time_start",
    "from": "time_start",
    "begin": "time_start",
    "time_end": "time_end",
    "end": "time_end",
    "to": "time_end",
    "approach": "approach",
    "direction": "approach",
    "lane": "approach",
    "location": "location",
    "detector": "location",
    "camera": "location",
}

# Exact ids of AGENTS.md §6; the CSV must use these.
VALID_CLASSES = tuple(VEHICLE_TYPES)
VALID_TURNS = ("L", "T", "R")

_SIMPLE_REQUIRED = frozenset({"time_start", "time_end", "count"})
# Presence of any of these means the header is a (broken) full-format header,
# not a simple one — otherwise a typo in `vehicle_class` would silently drop the
# turn/class data.
_FULL_MARKERS = frozenset({"intersection_id", "turn", "vehicle_class"})

_ACCEPTED_SCHEMAS = (
    "full: intersection_id, approach, turn, time_start, time_end, "
    "vehicle_class, count; "
    "simple_approach: time_start, time_end, approach, count "
    "(optional location); "
    "simple_intersection: time_start, time_end, count "
    "(optional approach/location)"
)
_ALIASES_TEXT = (
    "count|vehicles|volume|cars, time_start|start|from|begin, "
    "time_end|end|to, approach|direction|lane, location|detector|camera"
)

_CLOCK_RE = re.compile(r"^(\d{1,2}):([0-5]\d)$")
_COUNT_RE = re.compile(r"^\d+$")


@dataclass
class CsvError:
    """One validation error; ``row`` is a 1-based line number (header = 1)."""

    code: str
    row: int
    message: str


@dataclass
class CountsRow:
    """One validated count.

    For the simple formats ``intersection_id`` and ``turn`` are ``None``,
    ``approach`` is ``None`` for ``simple_intersection``, and
    ``vehicle_class`` is ``"car"`` (the only class the counts imply).
    """

    intersection_id: str | None
    approach: str | None
    turn: str | None
    time_start_s: int
    time_end_s: int
    vehicle_class: str
    count: int


@dataclass
class CountsResult:
    """Result of one strict parse; ``ok`` is true only when nothing failed."""

    ok: bool
    errors: list[CsvError]
    intersection_id: str | None
    format: str | None
    rows: list[CountsRow]
    classes_present: list[str]
    notes: list[str]


def parse_counts(csv_text: str) -> CountsResult:
    """Parse and validate `csv_text`; collect every row error (never just one)."""
    text = (csv_text or "").lstrip("\ufeff")
    records = list(_iter_records(text))
    if not records:
        return CountsResult(
            ok=False,
            errors=[_empty_error(0, "the uploaded CSV is empty")],
            intersection_id=None,
            format=None,
            rows=[],
            classes_present=[],
            notes=[],
        )

    header_line, header = records[0]
    notes: list[str] = []
    fmt, positions, header_error = _detect_schema(header_line, header, notes)
    if header_error is not None:
        return CountsResult(
            ok=False,
            errors=[header_error],
            intersection_id=None,
            format=None,
            rows=[],
            classes_present=[],
            notes=notes,
        )

    data = records[1:]
    if not data:
        return CountsResult(
            ok=False,
            errors=[_empty_error(header_line, "the CSV has a header but no count rows")],
            intersection_id=None,
            format=fmt,
            rows=[],
            classes_present=[],
            notes=notes,
        )

    errors: list[CsvError] = []
    intersection_id: str | None = None
    if fmt == "full":
        rows, lines = _parse_full_rows(data, positions, errors)
        intersection_id = _check_intersections(rows, lines, errors)
        _check_full_overlaps(rows, lines, errors)
        classes_present = sorted({row.vehicle_class for row in rows})
    else:
        rows = _parse_simple_rows(data, positions, fmt, errors, notes)
        classes_present = ["car"]

    # File-level checks above append out of row order; keep the UI list readable.
    errors.sort(key=lambda error: error.row)
    return CountsResult(
        ok=not errors,
        errors=errors,
        intersection_id=intersection_id,
        format=fmt,
        rows=rows,
        classes_present=classes_present,
        notes=notes,
    )


def parse_counts_file(csv_path: str | Path) -> CountsResult:
    """Read `csv_path` as UTF-8 (BOM tolerated) and parse it strictly."""
    return parse_counts(Path(csv_path).read_text(encoding="utf-8-sig"))


# --------------------------------------------------------------------------
# Header handling
# --------------------------------------------------------------------------


def _normalise_header(name: str) -> str:
    """Case/space-insensitive header token; does not touch the alias names."""
    return name.strip().lower().replace(" ", "_")


def _detect_schema(header_line: int, header: list[str], notes: list[str]):
    """Return ``(format, positions, error)``; exactly one side of the pair is set."""
    positions: dict[str, int] = {}
    seen: dict[str, str] = {}
    duplicates: list[str] = []
    unknown: list[str] = []

    for position, raw in enumerate(header):
        name = raw.strip()
        if not name:
            continue
        canonical = HEADER_ALIASES.get(_normalise_header(name))
        if canonical is None:
            unknown.append(name)
            continue
        if canonical in positions:
            duplicates.append(name)
            continue
        positions[canonical] = position
        seen[canonical] = name
        if name != canonical:
            notes.append(f"header alias: {name!r} read as {canonical!r}")

    full_intent = set(FULL_COLUMNS) <= set(positions)
    if full_intent:
        extras = sorted(set(positions) - set(FULL_COLUMNS))
        problems = []
        if extras:
            problems.append("unexpected column(s): " + ", ".join(repr(c) for c in extras))
        if unknown:
            problems.append("unrecognised column(s): " + ", ".join(repr(c) for c in unknown))
        if duplicates:
            problems.append("duplicate column(s): " + ", ".join(repr(c) for c in duplicates))
        if problems:
            return None, None, _header_error(
                header_line, header, "the full-format header must be exactly "
                + ", ".join(FULL_COLUMNS) + "; " + "; ".join(problems)
            )
        return "full", positions, None

    missing = sorted(_SIMPLE_REQUIRED - set(positions))
    if missing:
        return None, None, _header_error(
            header_line, header,
            "missing required column(s): " + ", ".join(repr(c) for c in missing),
        )
    full_markers = sorted(_FULL_MARKERS & set(positions))
    if full_markers:
        return None, None, _header_error(
            header_line, header,
            "the header contains full-format column(s) "
            + ", ".join(repr(c) for c in full_markers)
            + " but not all of " + ", ".join(FULL_COLUMNS),
        )
    if duplicates:
        return None, None, _header_error(
            header_line, header,
            "duplicate column(s): " + ", ".join(repr(c) for c in duplicates),
        )

    fmt = "simple_approach" if "approach" in positions else "simple_intersection"
    for canonical, name in seen.items():
        if canonical in _SIMPLE_REQUIRED or canonical == "approach":
            continue
        if canonical == "location":
            notes.append(
                f"location column {name!r} is informational only "
                "(recorded, not used in aggregation)"
            )
        else:
            notes.append(f"column {name!r} ignored: not part of the {fmt} schema")
    for name in unknown:
        notes.append(f"column {name!r} ignored: unrecognised header")
    return fmt, positions, None


def _header_error(header_line: int, header: list[str], detail: str) -> CsvError:
    found = ", ".join(repr(name.strip()) for name in header if name.strip()) or "(empty header)"
    return CsvError(
        "CSV_MISSING_COLUMNS",
        header_line,
        f"header not recognised ({detail}); found columns: {found}. "
        f"Accepted schemas — {_ACCEPTED_SCHEMAS}. "
        f"Common aliases also work: {_ALIASES_TEXT}.",
    )


# --------------------------------------------------------------------------
# Row handling
# --------------------------------------------------------------------------


def _iter_records(text: str):
    """Yield ``(start_line, record)`` for every non-blank CSV record."""
    reader = csv.reader(io.StringIO(text))
    previous_line = 0
    for record in reader:
        line = previous_line + 1
        previous_line = reader.line_num
        if not record or all(cell.strip() == "" for cell in record):
            continue
        yield line, record


def _cell(record: list[str], positions: dict[str, int], canonical: str) -> str:
    position = positions.get(canonical)
    if position is None or position >= len(record):
        return ""
    return record[position].strip()


def _common_fields(record: list[str], positions: dict[str, int], line: int, errors: list[CsvError]):
    """Validate the columns every format shares; return ``(start_s, end_s, count)``."""
    start_raw = _cell(record, positions, "time_start")
    end_raw = _cell(record, positions, "time_end")
    count_raw = _cell(record, positions, "count")

    start_s = _parse_clock(start_raw, "time_start", line, errors, allow_end_of_day=False)
    end_s = _parse_clock(end_raw, "time_end", line, errors, allow_end_of_day=True)
    count = _parse_count(count_raw, line, errors)

    if start_s is not None and end_s is not None and end_s <= start_s:
        errors.append(
            CsvError(
                "CSV_BAD_TIME_RANGE",
                line,
                f"time_end {end_raw!r} ({end_s} s) must be after time_start "
                f"{start_raw!r} ({start_s} s); every bin must have positive length",
            )
        )
    return start_s, end_s, count


def _parse_clock(raw: str, label: str, line: int, errors: list[CsvError], *, allow_end_of_day: bool):
    match = _CLOCK_RE.match(raw)
    if not match:
        hint = "" if not allow_end_of_day else " (time_end may also be 24:00)"
        errors.append(
            CsvError(
                "CSV_BAD_TIME",
                line,
                f"{label} must be HH:MM in 24-hour time (e.g. 07:30), got {raw!r}{hint}",
            )
        )
        return None

    hours = int(match.group(1))
    minutes = int(match.group(2))
    if hours == 24 and minutes == 0:
        if allow_end_of_day:
            return _END_OF_DAY_S
        errors.append(
            CsvError(
                "CSV_BAD_TIME",
                line,
                "time_start may not be 24:00 (that is the end of the day); "
                "use 00:00 for midnight",
            )
        )
        return None
    if hours > 23:
        errors.append(
            CsvError("CSV_BAD_TIME", line, f"{label} hour must be 00-23, got {raw!r}")
        )
        return None
    return hours * _SECONDS_PER_HOUR + minutes * _SECONDS_PER_MINUTE


def _parse_count(raw: str, line: int, errors: list[CsvError]):
    if not _COUNT_RE.match(raw):
        errors.append(
            CsvError(
                "CSV_BAD_COUNT",
                line,
                f"count must be a non-negative whole number of vehicles "
                f"(e.g. 300), got {raw!r}",
            )
        )
        return None
    return int(raw)


def _parse_full_rows(data, positions, errors):
    """Validate full-format rows; return ``(rows, line_numbers)`` in file order."""
    rows: list[CountsRow] = []
    lines: list[int] = []
    for line, record in data:
        errors_before = len(errors)
        intersection_id = _cell(record, positions, "intersection_id")
        approach = _cell(record, positions, "approach")
        turn_raw = _cell(record, positions, "turn")
        turn = turn_raw.upper()
        class_id = _cell(record, positions, "vehicle_class")
        start_s, end_s, count = _common_fields(record, positions, line, errors)

        if not intersection_id:
            errors.append(
                CsvError(
                    "CSV_EMPTY_INTERSECTION",
                    line,
                    "intersection_id is empty; every row must name the "
                    "intersection the counts belong to",
                )
            )
        if not approach:
            errors.append(
                CsvError(
                    "CSV_EMPTY_APPROACH",
                    line,
                    "approach is empty; every row must name an approach "
                    "(network label or compass direction)",
                )
            )
        if turn not in VALID_TURNS:
            errors.append(
                CsvError(
                    "CSV_BAD_TURN",
                    line,
                    f"turn must be one of {', '.join(VALID_TURNS)}, got {turn_raw!r}",
                )
            )
        if class_id not in VALID_CLASSES:
            errors.append(
                CsvError(
                    "CSV_UNKNOWN_CLASS",
                    line,
                    f"unknown vehicle_class {class_id!r}; valid classes are: "
                    + ", ".join(VALID_CLASSES),
                )
            )

        if len(errors) != errors_before:
            continue  # do not carry a half-valid row into the result
        rows.append(
            CountsRow(intersection_id, approach, turn, start_s, end_s, class_id, count)
        )
        lines.append(line)
    return rows, lines


def _parse_simple_rows(data, positions, fmt, errors, notes):
    """Validate simple rows, summing exact-window lane rows per approach."""
    rows: list[CountsRow] = []
    by_key: dict[tuple[str | None, int, int], int] = {}
    windows: dict[str | None, list[tuple[int, int, int]]] = {}
    row_counts: dict[tuple[str | None, int, int], int] = {}

    for line, record in data:
        errors_before = len(errors)
        approach = (
            _cell(record, positions, "approach") if fmt == "simple_approach" else None
        )
        if fmt == "simple_approach" and not approach:
            errors.append(
                CsvError(
                    "CSV_EMPTY_APPROACH",
                    line,
                    "approach is empty; every simple_approach row must name "
                    "an approach (e.g. N, S, E, W)",
                )
            )
        start_s, end_s, count = _common_fields(record, positions, line, errors)
        if len(errors) != errors_before:
            continue

        key = (approach, start_s, end_s)
        if key in by_key:
            rows[by_key[key]].count += count  # same (approach, exact window): lane row
            row_counts[key] += 1
            continue

        conflict = next(
            (
                window
                for window in windows.get(approach, [])
                if _overlaps(start_s, end_s, window[0], window[1])
            ),
            None,
        )
        if conflict is not None:
            label = "the intersection" if approach is None else f"approach {approach!r}"
            errors.append(
                CsvError(
                    "CSV_OVERLAP",
                    line,
                    f"window {_format_seconds(start_s)}-{_format_seconds(end_s)} for "
                    f"{label} partially overlaps row {conflict[2]} "
                    f"({_format_seconds(conflict[0])}-{_format_seconds(conflict[1])}); "
                    "time bins may only repeat exactly, never partially",
                )
            )
            continue

        windows.setdefault(approach, []).append((start_s, end_s, line))
        by_key[key] = len(rows)
        row_counts[key] = 1
        rows.append(CountsRow(None, approach, None, start_s, end_s, "car", count))

    for (approach, start_s, end_s), n_rows in row_counts.items():
        if n_rows > 1:
            label = "intersection total" if approach is None else f"approach {approach!r}"
            row = rows[by_key[(approach, start_s, end_s)]]
            notes.append(
                f"lane rows summed: {label} {_format_seconds(start_s)}-"
                f"{_format_seconds(end_s)} — {n_rows} rows, {row.count} vehicles"
            )
    return rows


# --------------------------------------------------------------------------
# Cross-row checks (full format)
# --------------------------------------------------------------------------


def _check_intersections(rows: list[CountsRow], lines: list[int], errors: list[CsvError]):
    """Reject a file that mixes intersection ids; return the single id, if any."""
    ids: list[str] = []
    offending_line: int | None = None
    for row, line in zip(rows, lines):
        identifier = row.intersection_id or ""
        if identifier not in ids:
            if ids and offending_line is None:
                offending_line = line
            ids.append(identifier)
    if len(ids) > 1:
        errors.append(
            CsvError(
                "CSV_MULTIPLE_INTERSECTIONS",
                offending_line if offending_line is not None else lines[0],
                "the file mixes intersection ids "
                + ", ".join(repr(identifier) for identifier in ids)
                + "; one counts CSV must describe exactly one intersection",
            )
        )
        return None
    return ids[0] if ids else None


def _check_full_overlaps(rows: list[CountsRow], lines: list[int], errors: list[CsvError]):
    """Strict overlap errors per (intersection_id, approach, turn, class)."""
    seen: dict[tuple, list[tuple[int, int, int]]] = {}
    for row, line in zip(rows, lines):
        key = (row.intersection_id, row.approach, row.turn, row.vehicle_class)
        for earlier_start, earlier_end, earlier_line in seen.setdefault(key, []):
            if _overlaps(row.time_start_s, row.time_end_s, earlier_start, earlier_end):
                errors.append(
                    CsvError(
                        "CSV_OVERLAP",
                        line,
                        f"window {_format_seconds(row.time_start_s)}-"
                        f"{_format_seconds(row.time_end_s)} for approach "
                        f"{row.approach!r}, turn {row.turn!r}, class "
                        f"{row.vehicle_class!r} overlaps row {earlier_line} "
                        f"({_format_seconds(earlier_start)}-"
                        f"{_format_seconds(earlier_end)})",
                    )
                )
        seen[key].append((row.time_start_s, row.time_end_s, line))


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------


def _overlaps(start_a: int, end_a: int, start_b: int, end_b: int) -> bool:
    """Half-open windows: touching bins (08:00 end / 08:00 start) do not overlap."""
    return start_a < end_b and start_b < end_a


def _format_seconds(total: int) -> str:
    hours, remainder = divmod(total, _SECONDS_PER_HOUR)
    return f"{hours:02d}:{remainder // _SECONDS_PER_MINUTE:02d}"


def _empty_error(row: int, detail: str) -> CsvError:
    return CsvError(
        "CSV_EMPTY",
        row,
        f"{detail}; expected a header row and at least one count row",
    )
