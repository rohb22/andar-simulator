"""Run the whole Phase-1 pipeline from one command: OSM + counts in, metrics out.

    .venv\\Scripts\\python.exe scripts\\run_headless.py

Defaults are the committed fixture intersection and its sample counts, so the
command works from a clean checkout. The pipeline reuses only the Phase-1
modules: `app.sim.permissions`, `app.sim.vtypes`, `app.sim.build_net`,
`app.demand.flows`, `app.sim.run` and `app.sim.metrics`. Nothing is simulated
that cannot be inspected afterwards: every intermediate file lands in `--out`.

Order matters for one dependency: the permission check reads vClass
permissions off the built `.net.xml`, so the network is built before the check
(even though Task 1.10 lists the check first). Remaps only affect
`vtypes.add.xml`, never the network, so the build order is otherwise free.

Logs and warnings go to stderr so stdout is exactly one JSON document:

* `REMAP:` / permission warnings are printed, never applied silently
  (AGENTS.md §6 "Check road permissions").
* Sanity checks follow AGENTS.md §13: zero completed vehicles fails the run
  (exit 1), teleports or collisions are reported loudly but do not fail it.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import argparse  # noqa: E402
import json  # noqa: E402
from datetime import datetime  # noqa: E402

from app import config  # noqa: E402
from app.demand.flows import FlowBuildError, build_flows, load_rows_naive  # noqa: E402
from app.sim.build_net import SumoError, build_from_osm  # noqa: E402
from app.sim.metrics import summarize  # noqa: E402
from app.sim.network import junction_approaches, load_net  # noqa: E402
from app.sim.permissions import check_permissions, fallback_remaps  # noqa: E402
from app.sim.run import SimRunError, SimRunner  # noqa: E402
from app.sim.vtypes import write_vtypes  # noqa: E402

# Committed test fixture used as the demo input (Task 1.2, Task 1.6).
FIXTURES_DIR = config.REPO_ROOT / "backend" / "tests" / "fixtures"
DEFAULT_OSM = FIXTURES_DIR / "crossing.osm.xml"
DEFAULT_CSV = FIXTURES_DIR / "demand_sample.csv"
# Scratch output directory under the gitignored data/ tree.
DEFAULT_OUT = config.TMP_DIR / "run1"

# Printed metrics are rounded for readability; metrics.json keeps full precision.
SUMMARY_NDIGITS = 2
# Task 1.10 sanity threshold (share of inserted vehicles left unfinished before
# the CLI warns). A CLI check, not a model parameter, so it lives here.
MAX_UNFINISHED_FRACTION = 0.15

# Unit conversions for formatting times of day, not model parameters.
_SECONDS_PER_HOUR = 3600
_SECONDS_PER_MINUTE = 60


def _log(message: str) -> None:
    """Print a progress or warning line to stderr, keeping stdout JSON-only."""
    print(message, file=sys.stderr)


def _hhmm(seconds: int) -> str:
    """Format seconds since midnight as ``HH:MM``, matching the demand CSV."""
    hours, rest = divmod(int(seconds), _SECONDS_PER_HOUR)
    minutes = rest // _SECONDS_PER_MINUTE
    return f"{hours:02d}:{minutes:02d}"


def pick_junction(net) -> tuple[str, int]:
    """Return ``(junction_id, incoming_edge_count)`` for the busiest junction.

    "Busiest" is the most non-internal incoming edges, the same measure
    `junction_approaches` uses. Ties break on the node id so repeated runs on
    the same network always pick the same junction.
    """
    best: tuple[tuple[int, str], str, int] | None = None
    for node in net.getNodes():
        if node.getID().startswith(":"):
            continue
        incoming = sum(
            1 for edge in node.getIncoming() if not edge.getID().startswith(":")
        )
        if incoming == 0:
            continue
        sort_key = (-incoming, node.getID())
        if best is None or sort_key < best[0]:
            best = (sort_key, node.getID(), incoming)

    if best is None:
        raise ValueError(
            "no junction with an incoming road was found in this network; "
            "check that the OSM file contains a connected road"
        )
    _, junction_id, incoming = best
    return junction_id, incoming


def aggregate_windows(rows: list[dict]) -> tuple[list[dict], str | None]:
    """Collapse several demand time bins into one average-rate window.

    Phase 1 evaluates a single typical interval. With one window the rows pass
    through untouched. With several, `build_flows` would sum per-bin *rates*,
    which is only the period average when every bin is the same length; instead
    each movement's counts are summed and re-dated onto the union window, so
    `build_flows` computes ``total_count / span``.

    Returns the rows to use and a human-readable note (None when there was only
    one window). Gaps and overlaps in the bins are named in the note rather than
    hidden, because both change what the averaged rate means.
    """
    windows = sorted({(row["time_start"], row["time_end"]) for row in rows})
    if len(windows) <= 1:
        return rows, None

    start = min(window[0] for window in windows)
    end = max(window[1] for window in windows)
    span = end - start

    totals: dict[tuple[str, str, str], int] = {}
    for row in rows:
        key = (row["approach"], row["turn"], row["vehicle_class"])
        totals[key] = totals.get(key, 0) + row["count"]

    aggregated = [
        {
            "intersection_id": rows[0].get("intersection_id", ""),
            "approach": approach,
            "turn": turn,
            "time_start": start,
            "time_end": end,
            "vehicle_class": class_id,
            "count": count,
        }
        for (approach, turn, class_id), count in sorted(totals.items())
    ]

    note = (
        f"MULTI-BIN: {len(windows)} time windows found; aggregating demand to "
        f"one average-rate window {_hhmm(start)}-{_hhmm(end)} "
        f"(sum of counts / {span} s). Phase 1 simulates one typical interval."
    )
    covered = sum(window[1] - window[0] for window in windows)
    if covered < span:
        note += (
            f" WARNING: the bins cover {covered} s of that {span} s span, so time "
            "outside the bins is counted as zero demand."
        )
    elif covered > span:
        note += (
            f" WARNING: the bins overlap (they cover {covered} s of a {span} s "
            "span); check the CSV before trusting the averaged rate."
        )
    return aggregated, note


def _rounded(value, ndigits: int = SUMMARY_NDIGITS):
    """Round floats recursively so the printed summary stays readable."""
    if isinstance(value, float):
        return round(value, ndigits)
    if isinstance(value, dict):
        return {key: _rounded(item, ndigits) for key, item in value.items()}
    return value


def _report_lines(
    *,
    args: argparse.Namespace,
    net_path: Path,
    junction_id: str,
    junction_note: str,
    approaches: list,
    row_count: int,
    windows: list[tuple[int, int]],
    vtypes_path: Path,
    routes_path: Path,
    remaps: dict[str, str],
    permission_warnings: list[str],
    sim,
    metrics: dict,
    checks: list[str],
) -> list[str]:
    """Build the plain-text run report written next to metrics.json."""
    approach_text = ", ".join(
        f"{approach.label}={approach.edge_id}" for approach in approaches
    )
    window_text = ", ".join(f"{_hhmm(start)}-{_hhmm(end)}" for start, end in windows)
    permission_text = "\n".join(
        [f"  {warning}" for warning in permission_warnings] or ["  all classes allowed"]
    )
    remap_text = (
        ", ".join(f"{class_id} -> {vclass}" for class_id, vclass in remaps.items())
        or "none"
    )

    lines = [
        "ANDAR Simulator - headless run report",
        "=====================================",
        f"generated: {datetime.now().isoformat(timespec='seconds')}",
        "",
        "inputs",
        f"  osm: {args.osm}",
        f"  csv: {args.csv}",
        f"  junction: {junction_id} ({junction_note})",
        f"  seconds: {args.seconds}",
        f"  seed: {args.seed}",
        "",
        "network",
        f"  net: {net_path}",
        f"  plain: {Path(args.out) / 'plain' / 'base'}.{{nod,edg,con,tll,typ}}.xml",
        f"  approaches: {approach_text}",
        "",
        "demand",
        f"  rows read: {row_count}",
        f"  time windows: {window_text}",
        f"  flows: {routes_path}",
        "",
        "permissions",
        permission_text,
        f"  remaps: {remap_text}",
        "",
        "vehicle types",
        f"  {vtypes_path}",
        "",
        "simulation",
        f"  teleports (stderr count): {sim.teleports}",
        f"  collisions (stderr count): {sim.collisions}",
        "",
        "metrics (simulated estimates)",
        json.dumps(_rounded(metrics), indent=2),
        "",
        "sanity checks (AGENTS.md §13)",
    ]
    if checks:
        lines += [f"  {check}" for check in checks]
    else:  # pragma: no cover - run() always records at least one check
        lines.append("  none")
    return lines


def run(args: argparse.Namespace) -> int:
    """Execute the pipeline for parsed `args` and return the process exit code."""
    osm_path = Path(args.osm)
    csv_path = Path(args.csv)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    _log(f"[1/6] building network from {osm_path}")
    net_path = build_from_osm(osm_path, out_dir / "net", out_dir / "plain" / "base")
    net = load_net(net_path)

    if args.junction:
        junction_id = args.junction
        incoming = len(junction_approaches(net, junction_id))
        junction_note = f"given; {incoming} incoming edges"
        _log(f"junction {junction_id!r} (given): {incoming} incoming edges")
    else:
        junction_id, incoming = pick_junction(net)
        junction_note = f"auto-picked; {incoming} incoming edges"
        _log(
            f"Auto-picked junction {junction_id!r} "
            f"with {incoming} incoming edges"
        )

    _log(f"[2/6] checking vClass permissions at junction {junction_id!r}")
    permission_report = check_permissions(net_path, junction_id)
    remaps, permission_warnings = fallback_remaps(permission_report["banned"])
    for warning in permission_warnings:
        _log(warning)
    if not permission_warnings:
        _log(
            f"all {len(permission_report['classes'])} vehicle classes are allowed "
            f"on all {len(permission_report['edges'])} checked edges"
        )

    vtypes_path = write_vtypes(out_dir / "vtypes.add.xml", remaps=remaps)
    _log(f"wrote {vtypes_path}")

    _log(f"[3/6] loading demand from {csv_path}")
    rows = load_rows_naive(csv_path)
    row_count = len(rows)
    windows = sorted({(row["time_start"], row["time_end"]) for row in rows})
    rows, window_note = aggregate_windows(rows)
    if window_note:
        _log(window_note)

    routes_path = build_flows(
        net,
        junction_id,
        rows,
        out_dir / "flows.rou.xml",
        begin_s=0,
        end_s=args.seconds,
    )
    _log(f"[4/6] wrote {routes_path}")

    _log(f"[5/6] running SUMO for {args.seconds} s (seed {args.seed})")
    sim = SimRunner().run(
        net_path,
        routes_path,
        [vtypes_path],
        out_dir,
        seed=args.seed,
        begin_s=0,
        end_s=args.seconds,
    )

    # warmup_s=0: warm-up applies to per-period flows in Phase 2, not to this
    # single-interval CLI run (Task 1.10).
    metrics = summarize(
        net_path,
        junction_id,
        sim.paths,
        warmup_s=0,
        eval_s=args.seconds,
        end_s=args.seconds,
    )

    checks: list[str] = []
    if sim.teleports > 0 or sim.collisions > 0:
        warning = (
            f"WARNING: {sim.teleports} teleports, {sim.collisions} collisions "
            "— investigate (AGENTS §13)"
        )
        checks.append(warning)
        _log(warning)

    inserted = metrics["inserted"]
    unfinished = inserted - metrics["completed"]
    if inserted > 0 and unfinished > MAX_UNFINISHED_FRACTION * inserted:
        note = (
            f"NOTE: {unfinished} of {inserted} inserted vehicles did not complete "
            f"({unfinished / inserted:.1%} > {MAX_UNFINISHED_FRACTION:.0%}) — "
            "possible gridlock / demand too high"
        )
        checks.append(note)
        _log(note)

    failed = metrics["completed"] == 0
    if failed:
        checks.append("ERROR: vehicles never exited — investigate")
    elif not checks:
        checks.append(
            f"OK: {metrics['completed']} of {inserted} inserted vehicles completed, "
            "0 teleports, 0 collisions"
        )

    metrics_path = out_dir / "metrics.json"
    metrics_path.write_text(
        json.dumps(metrics, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    report_path = out_dir / "run_report.txt"
    report_path.write_text(
        "\n".join(
            _report_lines(
                args=args,
                net_path=net_path,
                junction_id=junction_id,
                junction_note=junction_note,
                approaches=junction_approaches(net, junction_id),
                row_count=row_count,
                windows=windows,
                vtypes_path=vtypes_path,
                routes_path=routes_path,
                remaps=remaps,
                permission_warnings=permission_warnings,
                sim=sim,
                metrics=metrics,
                checks=checks,
            )
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    _log(f"[6/6] wrote {metrics_path} and {report_path}")

    if failed:
        _log("ERROR: vehicles never exited — investigate")
        return 1

    summary = {
        "out": str(out_dir),
        "junction": junction_id,
        "seconds": args.seconds,
        "seed": args.seed,
        **metrics,
    }
    print(json.dumps(_rounded(summary), indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Command-line interface (defaults per docs/tasks/phase-1.md Task 1.10)."""
    parser = argparse.ArgumentParser(
        description=(
            "Run the Phase-1 headless pipeline: OSM + traffic counts in, "
            "per-approach metrics out. Results are simulated estimates."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--osm", default=str(DEFAULT_OSM), help="OSM file to import")
    parser.add_argument("--csv", default=str(DEFAULT_CSV), help="traffic-count CSV")
    parser.add_argument(
        "--junction",
        default=None,
        help=(
            "junction id; when omitted, auto-picks the junction with the most "
            "incoming edges and prints the picked id"
        ),
    )
    parser.add_argument(
        "--seconds",
        type=int,
        default=600,
        help="simulated seconds, starting at 0",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=config.SEEDS[0],
        help="SUMO random seed (fixed seeds make runs reproducible)",
    )
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="output directory")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Parse `argv` (default: sys.argv) and run the pipeline."""
    args = build_parser().parse_args(argv)
    if args.seconds <= 0:
        _log(f"ERROR: --seconds must be positive, got {args.seconds}")
        return 2
    try:
        return run(args)
    except (SumoError, SimRunError, FlowBuildError, ValueError, RuntimeError) as exc:
        # Expected failures (bad input, SUMO error, missing SUMO_HOME) get a
        # one-line message instead of a traceback; nothing is hidden.
        _log(f"ERROR: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
