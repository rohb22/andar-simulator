"""Generate ``counts_full.csv``: the sample demand replicated into 8 hourly bins.

Task 2.13 needs full-format demand that covers all four configured periods so the
optimizer can be exercised end to end (AM, midday, PM and night). The Phase-1
sample is a single 07:00-08:00 hour, so this generator copies every one of its
movement rows into four two-hour period pairs, scaling the counts:

    07:00 & 08:00  AM Peak   x 1.0   (the sample's own hour)
    12:00 & 13:00  Midday    x 0.6
    17:00 & 18:00  PM Peak   x 1.2
    22:00 & 23:00  Night     x 0.2

Each count becomes ``int(round(base * factor))``; the intersection id, approach,
turn, vehicle class and the one-hour window length stay exactly as uploaded. The
result is a plain AGENTS.md §7 full-format CSV — no turn, class or approach
dimension is invented here (that honesty rule belongs to the simple formats).

The factors are a test-fixture convenience for producing a plausible daily
profile, not a model of any real intersection: the file is generated and
committed so tests and the CLI verify runs need no extra step.

Run from the repo root:

    .venv\\Scripts\\python.exe backend\\tests\\fixtures\\make_counts_full.py
"""

import csv
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE_CSV = HERE / "demand_sample.csv"
OUTPUT_CSV = HERE / "counts_full.csv"

# (bin start hour, profile factor). The bin always lasts one hour (Task 2.13).
BIN_PROFILE = (
    (7, 1.0),  # AM peak — the sample's own hour
    (8, 1.0),
    (12, 0.6),  # midday
    (13, 0.6),
    (17, 1.2),  # PM peak
    (18, 1.2),
    (22, 0.2),  # night
    (23, 0.2),
)

# One-hour bins, expressed in hours (the fixture format is HH:MM, not seconds).
BIN_HOURS = 1


def _hhmm(hour: int) -> str:
    """Format a whole hour as the CSV's ``HH:MM`` clock value."""
    return f"{hour:02d}:00"


def build_rows(source_rows: list[dict]) -> list[dict]:
    """Replicate every source row into each bin of `BIN_PROFILE`, scaled."""
    rows: list[dict] = []
    for start_hour, factor in BIN_PROFILE:
        start = _hhmm(start_hour)
        end = _hhmm(start_hour + BIN_HOURS)
        for source in source_rows:
            row = dict(source)
            row["time_start"] = start
            row["time_end"] = end
            row["count"] = str(int(round(int(source["count"]) * factor)))
            rows.append(row)
    return rows


def write_counts_full(source_csv: Path = SOURCE_CSV, out_csv: Path = OUTPUT_CSV) -> Path:
    """Write the full-format fixture from `source_csv`; return the output path.

    The source header order is preserved, so the output is a drop-in
    replacement for the sample wherever a full-format CSV is expected.
    """
    with open(source_csv, encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = list(reader.fieldnames or [])
        source_rows = list(reader)

    rows = build_rows(source_rows)
    with open(out_csv, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return out_csv


def main() -> int:
    """Regenerate the committed fixture and report what was written."""
    out_csv = write_counts_full()
    print(f"wrote {out_csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
