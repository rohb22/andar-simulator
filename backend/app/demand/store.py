"""Persist validated counts per project and summarise them by time-of-day period.

Task 2.2. Two responsibilities:

* ``save_counts`` / ``load_counts`` keep, inside ``<project>/demand``, the
  uploaded CSV verbatim (``counts.csv``) plus the parsed, validated rows
  (``counts.json``). The detected ``format`` is stored too: ``full`` rows pass
  straight through the pipeline while the two simple schemas still need the
  labeled expansion of Task 2.3, so downstream code must not have to re-parse
  the CSV to find out which kind of data it has.
* ``period_summary`` assigns whole time bins to the periods in
  ``config.PERIODS`` and reports how much of each period the data actually
  covers. A period with no data is ``no_data`` — it is never filled with
  invented demand (AGENTS.md §7).

Assignment rule: a bin belongs to the period whose window overlaps *more than
half* of the bin's minutes. Exactly 50 % is not enough (the data must speak for
the majority of the bin), and an exact tie between two periods goes to the
earlier one in ``PERIODS`` order. ``night`` wraps midnight, so its window is
evaluated as two same-day pieces, ``[22:00, 24:00)`` and ``[00:00, 06:00)``.
Counts bins themselves can never cross midnight: the parser rejects
``time_end <= time_start`` and caps ``time_end`` at ``24:00``, so only the
period window needs splitting.

Bins are assigned whole — never split at a period boundary — because splitting
a count would invent a rate nobody measured. Consequently ``covered_minutes``
is the sum of the assigned bins' own durations, not the nominal period length:
a 1-hour bin still counts as 60 covered minutes even if a few of them fall
outside the nominal window. That is the honest base for turning counts into
rates (Task 2.4).

Bins that match no period are returned by ``unassigned_bins`` — reported, never
silently dropped. They are deliberately not merged into any period summary,
because that would pretend the data belongs to a peak it was not counted for.
"""

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from app.config import PERIODS
from app.demand.csv_parse import CountsResult, CountsRow, parse_counts

# Unit conversions, not model parameters (same convention as csv_parse.py).
_SECONDS_PER_HOUR = 3600
_SECONDS_PER_MINUTE = 60
_END_OF_DAY_S = 24 * _SECONDS_PER_HOUR

# File names inside the project's ``demand/`` folder.
COUNTS_CSV = "counts.csv"
COUNTS_JSON = "counts.json"

STATUS_COMPLETE = "complete"
STATUS_NO_DATA = "no_data"


@dataclass
class PeriodSummary:
    """Coverage of one ``config.PERIODS`` entry by the uploaded counts."""

    period_id: str
    label: str
    window: str  # "07:00-09:00", exactly as configured
    status: str  # STATUS_COMPLETE | STATUS_NO_DATA
    covered_minutes: int  # sum of the assigned bins' own durations
    total_vehicles: int  # sum of the assigned rows' counts
    bins: int  # number of distinct assigned time bins
    bin_windows: list[str]  # the assigned bins, in file order, e.g. "07:00-08:00"
    # Full format only: movements ("N/L/car") present in some covered bin of
    # this period but absent from another. Absence is read as zero vehicles;
    # the string list is what the UI must show so the assumption is visible.
    assumed_zero: list[str]

    @property
    def covered_seconds(self) -> int:
        """Covered time in seconds, the rate base used by Task 2.4."""
        return self.covered_minutes * _SECONDS_PER_MINUTE

    @property
    def is_complete(self) -> bool:
        return self.status == STATUS_COMPLETE


@dataclass
class UnassignedBin:
    """A time bin that overlaps no period by more than half of its minutes."""

    window: str
    minutes: int
    rows: int
    total_vehicles: int


def demand_dir(project_dir: str | Path) -> Path:
    """The project's demand folder, e.g. ``data/projects/<id>/demand``."""
    return Path(project_dir) / "demand"


def save_counts(project_dir: str | Path, csv_text: str) -> CountsResult:
    """Strict-parse `csv_text` and store it under ``<project_dir>/demand``.

    Returns the parse result either way. On failure nothing is written — not
    even a directory — so an earlier, valid upload is left untouched and the
    caller can show the error list (AGENTS.md §7: never carry invalid demand
    forward, never repair it silently).
    """
    counts = parse_counts(csv_text)
    if not counts.ok:
        return counts

    target = demand_dir(project_dir)
    target.mkdir(parents=True, exist_ok=True)
    # Raw upload, byte-for-byte, so the exact documented input stays auditable.
    (target / COUNTS_CSV).write_text(csv_text, encoding="utf-8", newline="")

    payload = {
        "format": counts.format,
        "intersection_id": counts.intersection_id,
        "classes_present": counts.classes_present,
        "notes": counts.notes,
        "rows": [asdict(row) for row in counts.rows],
    }
    (target / COUNTS_JSON).write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return counts


def load_counts(project_dir: str | Path) -> CountsResult | None:
    """Load the stored parsed counts, or ``None`` when nothing was saved yet."""
    path = demand_dir(project_dir) / COUNTS_JSON
    if not path.is_file():
        return None

    payload = json.loads(path.read_text(encoding="utf-8"))
    return CountsResult(
        ok=True,
        errors=[],
        intersection_id=payload.get("intersection_id"),
        format=payload["format"],
        rows=[CountsRow(**row) for row in payload["rows"]],
        classes_present=list(payload.get("classes_present", [])),
        notes=list(payload.get("notes", [])),
    )


def period_for_bin(start_s: int, end_s: int) -> str | None:
    """Return the period id owning this bin, or ``None`` if no period claims it.

    Rule: more than half of the bin's seconds must fall inside the period
    (exactly half is not enough); an exact tie goes to the earlier period in
    ``PERIODS`` order. The strict ``>`` comparison below implements both: equal
    overlap leaves the earlier period selected, and equality with half the bin
    is rejected by the final check.
    """
    bin_s = end_s - start_s
    if bin_s <= 0:
        raise ValueError(
            f"bad time bin {start_s}-{end_s} s: every bin must end after it starts"
        )
    if start_s < 0 or end_s > _END_OF_DAY_S:
        raise ValueError(
            f"bad time bin {start_s}-{end_s} s: bins must lie inside one day "
            "(the counts parser guarantees this)"
        )

    best_index: int | None = None
    best_overlap = 0
    for index, (_period_id, _label, start, end) in enumerate(PERIODS):
        overlap = _overlap_seconds(start_s, end_s, start, end)
        if overlap > best_overlap:
            best_overlap = overlap
            best_index = index

    if best_index is None or 2 * best_overlap <= bin_s:
        return None
    return PERIODS[best_index][0]


def period_summary(counts: CountsResult) -> list[PeriodSummary]:
    """Summarise `counts` per configured period, in ``PERIODS`` order.

    Every configured period appears, ``no_data`` when nothing overlaps it.
    Movement gaps are reported only for the full format: simple rows have
    ``turn=None``, so their turn/class gaps are the expansion engine's job
    (Task 2.3) and must not be guessed here.
    """
    _require_valid(counts)
    assigned = _assigned_bins(counts.rows)

    summaries: list[PeriodSummary] = []
    for period_id, label, start, end in PERIODS:
        bins = assigned.get(period_id, [])
        summaries.append(
            PeriodSummary(
                period_id=period_id,
                label=label,
                window=f"{start}-{end}",
                status=STATUS_COMPLETE if bins else STATUS_NO_DATA,
                covered_minutes=sum(
                    (bin_end - bin_start) // _SECONDS_PER_MINUTE
                    for (bin_start, bin_end), _rows in bins
                ),
                total_vehicles=sum(
                    row.count for _window, rows in bins for row in rows
                ),
                bins=len(bins),
                bin_windows=[
                    f"{_clock(bin_start)}-{_clock(bin_end)}"
                    for (bin_start, bin_end), _rows in bins
                ],
                assumed_zero=_assumed_zero(bins) if counts.format == "full" else [],
            )
        )
    return summaries


def unassigned_bins(counts: CountsResult) -> list[UnassignedBin]:
    """Bins no period claims, grouped by window and summed (reported, not dropped)."""
    _require_valid(counts)
    assigned = _assigned_bins(counts.rows)
    claimed = {key for period_bins in assigned.values() for key, _rows in period_bins}

    result: list[UnassignedBin] = []
    for (start_s, end_s), rows in _group_by_window(counts.rows).items():
        if (start_s, end_s) in claimed:
            continue
        result.append(
            UnassignedBin(
                window=f"{_clock(start_s)}-{_clock(end_s)}",
                minutes=(end_s - start_s) // _SECONDS_PER_MINUTE,
                rows=len(rows),
                total_vehicles=sum(row.count for row in rows),
            )
        )
    return result


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _require_valid(counts: CountsResult) -> None:
    """Refuse to summarise a failed parse instead of working on its partial rows."""
    if not counts.ok:
        raise ValueError(
            "counts failed validation: fix the CSV errors first — a partial "
            "parse must not be summarised as if it were the demand"
        )


def _group_by_window(rows: list[CountsRow]) -> dict[tuple[int, int], list[CountsRow]]:
    """Group rows by their exact ``(start_s, end_s)`` window, in file order."""
    grouped: dict[tuple[int, int], list[CountsRow]] = {}
    for row in rows:
        grouped.setdefault((row.time_start_s, row.time_end_s), []).append(row)
    return grouped


def _assigned_bins(
    rows: list[CountsRow],
) -> dict[str, list[tuple[tuple[int, int], list[CountsRow]]]]:
    """Group the rows' bins by the period they belong to."""
    assigned: dict[str, list[tuple[tuple[int, int], list[CountsRow]]]] = {}
    for window, bin_rows in _group_by_window(rows).items():
        period_id = period_for_bin(*window)
        if period_id is not None:
            assigned.setdefault(period_id, []).append((window, bin_rows))
    return assigned


def _assumed_zero(bins: list[tuple[tuple[int, int], list[CountsRow]]]) -> list[str]:
    """Movements missing from some covered bin of this period, e.g. ``"N/L/car"``.

    The movement set is everything the period's own rows name; a movement absent
    from one of its covered bins is read as zero vehicles for that bin (a
    detector that reported nothing rather than an unknown). Sorted so the UI
    output is stable.
    """
    present_per_bin = {
        window: {
            (row.approach or "?", row.turn or "?", row.vehicle_class) for row in rows
        }
        for window, rows in bins
    }
    movements = set().union(*present_per_bin.values()) if present_per_bin else set()

    gaps = {
        "/".join(movement)
        for present in present_per_bin.values()
        for movement in movements - present
    }
    return sorted(gaps)


def _overlap_seconds(bin_start: int, bin_end: int, start: str, end: str) -> int:
    """Seconds of ``[bin_start, bin_end)`` inside the configured period window.

    ``start >= end`` in ``HH:MM`` means the period wraps midnight (``night``);
    it is then the union of two pieces inside the same day.
    """
    start_s = _hhmm_to_seconds(start)
    end_s = _hhmm_to_seconds(end)
    if start_s < end_s:
        windows = [(start_s, end_s)]
    else:
        windows = [(start_s, _END_OF_DAY_S), (0, end_s)]
    return sum(
        max(0, min(bin_end, window_end) - max(bin_start, window_start))
        for window_start, window_end in windows
    )


def _hhmm_to_seconds(value: str) -> int:
    """``"HH:MM"`` (trusted config value) to seconds since midnight."""
    hours, minutes = value.strip().split(":")
    return int(hours) * _SECONDS_PER_HOUR + int(minutes) * _SECONDS_PER_MINUTE


def _clock(total_s: int) -> str:
    """Seconds since midnight back to ``"HH:MM"`` (``86400`` prints as ``24:00``)."""
    hours, rest = divmod(total_s, _SECONDS_PER_HOUR)
    return f"{hours:02d}:{rest // _SECONDS_PER_MINUTE:02d}"
