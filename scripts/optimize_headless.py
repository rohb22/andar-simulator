"""One command: counts CSV + OSM in, a recommended scheme per period out (Task 2.13).

    .venv\\Scripts\\python.exe scripts\\optimize_headless.py

Defaults are the committed fixture network and its full-format counts, so the
command works from a clean checkout. The pipeline is the Phase-2 chain, not a
re-implementation of it:

    build net (1.3) -> strict CSV parse (2.1) -> expand simple counts (2.3)
    -> per requested period: optimize_period (2.13: flows 2.4, before 2.9,
       Webster 2.6, candidates 2.7, evaluation 2.10 + cache 2.11, GEH 2.12)

Every number printed is a **simulated estimate** (AGENTS.md §9), and every
inferred dimension is printed next to it (AGENTS.md §7): a run on simple counts
says ``observed totals + assumed splits`` and lists each assumption.

The scheme is the project's **phase plan**: ``<out>/net/phases.json`` when one
is stored beside the built network, otherwise the per-approach default (one
phase per incoming approach, addendum P.1). Webster splits the cycle across
those phases by demand and each phase's real movements are written into the
signal program, so the reported plan is the plan that was simulated.

Honest reporting, never a silent fill:

* A period with no counts prints the ``no data`` refusal and is skipped; the
  process still exits 0, because "this period was not counted" is a finding,
  not a crash (the refusal itself is the important output).
* ``--cycle`` outside ``config.MIN_CYCLE_S..MAX_CYCLE_S`` is refused plainly
  with exit 1 — an operator's cycle is never silently clamped.
* Teleports and collisions are counted on every evaluation and printed when
  non-zero (AGENTS.md §13).

``results.json`` in ``--out`` holds the full machine-readable result (the same
shape `optimize_period` returns, with dataclasses exported), including per-seed
metrics, the objective weights, the demand basis and the assumptions.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
# Sibling scripts folder, for the junction picker shared with run_headless.py
# (the Phase-2 rule: import what exists, never re-implement it).
sys.path.insert(0, str(Path(__file__).resolve().parent))

import argparse  # noqa: E402
import json  # noqa: E402
from datetime import datetime  # noqa: E402

from app import config  # noqa: E402
from app.demand.csv_parse import parse_counts_file  # noqa: E402
from app.demand.expand import expand_counts  # noqa: E402
from app.demand.flows import FlowBuildError  # noqa: E402
from app.optimize.baseline import BASELINE_MODES, baseline_from_request  # noqa: E402
from app.optimize.cache import RunCache  # noqa: E402
from app.optimize.geh import GEH_MATCH_LIMIT  # noqa: E402
from app.optimize.optimizer import (  # noqa: E402
    curation_for_project,
    effective_junction_id,
    normalise_net_for_cache,
    optimize_period,
    result_for_json,
)
from app.sim.build_net import SumoError, build_from_osm  # noqa: E402
from app.sim.curation import intersection_path  # noqa: E402
from app.sim.curation import movements as curated_movements  # noqa: E402
from app.sim.network import load_net  # noqa: E402
from app.sim.run import SimRunError  # noqa: E402
from run_headless import pick_junction  # noqa: E402

# Committed fixtures used as defaults (Task 1.2, Task 2.13).
FIXTURES_DIR = config.REPO_ROOT / "backend" / "tests" / "fixtures"
DEFAULT_OSM = FIXTURES_DIR / "crossing.osm.xml"
DEFAULT_CSV = FIXTURES_DIR / "counts_full.csv"
# Scratch output directory under the gitignored data/ tree.
DEFAULT_OUT = config.TMP_DIR / "opt1"

# Printed metrics are rounded for readability; results.json keeps full precision.
SUMMARY_NDIGITS = 2
# Size of the printed rule line between period blocks (presentation only).
_RULE_WIDTH = 78


def _log(message: str) -> None:
    """Progress and warnings go to stderr; stdout carries the report."""
    print(message, file=sys.stderr)


def _metric(value, ndigits: int = SUMMARY_NDIGITS) -> str:
    """One rounded number for the report (``None`` never reaches here)."""
    return f"{float(value):.{ndigits}f}"


def _window_text(result: dict) -> str:
    """``Period: AM Peak (am_peak) 07:00-09:00`` — the reader's anchor."""
    return (
        f"Period: {result['period_label']} ({result['period_id']}) "
        f"{result['window']}"
    )


def _assumption_lines(assumptions: list) -> list[str]:
    """One line per Task 2.3 assumption, with the values actually used."""
    lines = []
    for assumption in assumptions:
        line = f"  - {assumption.kind}: {assumption.detail}"
        if assumption.values:
            line += "  " + json.dumps(assumption.values, ensure_ascii=False)
        lines.append(line)
    return lines


def _scenario_line(prefix: str, evaluation: dict) -> str:
    """Before/after metrics line: delay / queue / throughput, score ± std."""
    metrics = evaluation["metrics_mean"]
    return (
        f"{prefix}: avg delay {_metric(metrics['avg_delay_s'])} s / "
        f"avg queue {_metric(metrics['avg_queue_veh'])} veh / "
        f"throughput {_metric(metrics['throughput_vph'])} vph   "
        f"score {_metric(evaluation['score_mean'])} ± "
        f"{_metric(evaluation['score_std'])}"
    )


def _plan_line(plan) -> str:
    """``phases: Northbound 30s / Eastbound 20s / ... / cycle 72s`` (+ operator).

    One entry per phase, in the plan's own order. The phase names come from the
    project's stored/default phase plan (``net/phases.json`` beside the built
    net), which the optimizer splits; a phase serves exactly one approach.
    """
    phases = " / ".join(f"{phase.name} {phase.green_s}s" for phase in plan.phases)
    line = f"Plan   : phases: {phases} / cycle {plan.cycle_s}s"
    if plan.cycle_source == "operator":
        line += " (operator-set)"
    return line


def _bounds_line(result: dict) -> str:
    """Which bound shaped the plan: the operator clamps or the Webster optimum."""
    constraints = result.get("constraints")
    if not constraints:
        return "Bounds : not reported by this result"
    binding = list(constraints.get("binding") or [])
    if not binding:
        return (
            "Bounds : none — Webster optimum for these counts "
            f"(hold {constraints['min_hold_s']} s not binding)"
        )
    names = {
        "min_hold": f"minimum hold {constraints['min_hold_s']} s",
        "max_cycle": f"maximum cycle {constraints['max_cycle_s']} s",
        "fixed_cycle": f"fixed cycle {constraints['fixed_cycle_s']} s",
    }
    return "Bounds : " + " + ".join(names.get(name, name) for name in binding)


def _validation_line(validation: dict) -> str:
    """GEH status WITH its level (Task 2.12: never finer than the data)."""
    level = validation["level"]
    if validation["status"] == "no_data":
        return f"Validation: no data at {level} level — {validation.get('note', '')}"
    return (
        f"Validation: {validation['status']} at {level} level "
        f"(GEH < {GEH_MATCH_LIMIT:g} for {_metric(validation['pct_under_5'], 1)}% "
        "of values)"
    )


def _sanity_line(result: dict) -> str:
    """Teleports/collisions across every evaluated scenario (AGENTS.md §13)."""
    teleports = 0
    collisions = 0
    for side in ("before", "after"):
        for run in result[side]["runs"]:
            teleports += int(run["metrics"].get("teleports", 0))
            collisions += int(run["metrics"].get("collisions", 0))
    return (
        f"Sanity : {teleports} teleports, {collisions} collisions across the "
        "before/after runs"
    )


def _report(result: dict) -> list[str]:
    """The printed block for one period: window, basis, before/after, plan, GEH."""
    lines = ["", "=" * _RULE_WIDTH, _window_text(result), "=" * _RULE_WIDTH]

    if result["status"] != "complete":
        # no_data / saturated: the refusal IS the result, never filled in.
        lines.append(f"SKIPPED ({result['status']}): {result['message']}")
        return lines

    lines.append(f"Demand basis: {result['demand_basis']}")
    lines.extend(_assumption_lines(result["assumptions"]))
    baseline = result.get("baseline")
    if isinstance(baseline, dict) and baseline.get("description"):
        # Name what the comparison is against before showing the before run.
        lines.append(f"Compared with: {baseline['description']}")
    lines.append(_scenario_line("Before ", result["before"]))
    lines.append(_scenario_line("After  ", result["after"]))
    lines.append(_plan_line(result["plan"]))
    lines.append(_bounds_line(result))
    lines.append(_validation_line(result["validation"]))
    lines.append(_sanity_line(result))
    for note in result.get("notes", []):
        lines.append(f"NOTE   : {note}")
    if result.get("warning"):
        lines.append(f"WARNING: {result['warning']}")
    lines.append(
        f"Work   : {result['candidates_evaluated']} candidates on "
        f"{len(result['seeds'])} seed(s), {result['wall_time_s']} s, "
        f"{result['cache_hits']} cache hit(s)"
    )
    # The verdict closes the report, exactly as it closes the plan text, so the
    # decision is the last thing printed — not a table an operator must read.
    recommendation = result.get("recommendation")
    if recommendation is not None:
        lines.append(f"Recommendation: {recommendation['text']}")
    return lines


def run(args: argparse.Namespace) -> int:
    """Execute the pipeline for parsed `args`; return the process exit code."""
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    _log(f"[1/4] building network from {args.osm}")
    net_path = build_from_osm(Path(args.osm), out_dir / "net", out_dir / "plain" / "base")
    # Stable bytes across rebuilds, so the run cache can recognise a repeated
    # run of the same network (AGENTS.md §11).
    normalise_net_for_cache(net_path)
    net = load_net(net_path)
    junction_id, incoming = pick_junction(net)
    _log(f"junction {junction_id!r} (auto-picked, {incoming} incoming edges)")

    _log(f"[2/4] parsing counts from {args.csv}")
    counts = parse_counts_file(args.csv)
    if not counts.ok:
        for error in counts.errors:
            _log(f"  line {error.row}: {error.code}: {error.message}")
        _log("ERROR: the counts CSV failed validation; nothing was optimized")
        return 1

    # Addendum C.3: the curated intersection decides the arms. A project folder
    # that carries `net/intersection.json` (the CLI's --out) is used as stored;
    # with none, the junction's default curation reproduces the old behaviour.
    document, arm_list, tokens = curation_for_project(net, net_path, junction_id)
    # A stored curation's centre is the human's decision and wins over the
    # auto-picked junction, so phases and TLS validation target the same node.
    curated_junction = effective_junction_id(None, net, document=document)
    if curated_junction and curated_junction != junction_id:
        _log(
            f"curation centre {curated_junction!r} overrides "
            f"junction {junction_id!r}"
        )
        junction_id = curated_junction
    _log(
        f"curation: {'stored' if intersection_path(out_dir).is_file() else 'default'} "
        f"— {len(arm_list)} kept entering arm(s)"
    )
    approaches = [tokens[arm.edge_id] for arm in arm_list]
    available_turns: dict[str, set[str]] = {
        token: set() for token in tokens.values()
    }
    for movement in curated_movements(document, net):
        token = tokens.get(movement.from_edge_id)
        if token is not None:
            available_turns[token].add(movement.turn)
    expanded = expand_counts(
        counts,
        approaches,
        assume_ph_mix=True if args.ph_mix else None,
        available_turns=available_turns,
    )
    _log(
        f"demand: {counts.format}, {len(counts.rows)} uploaded row(s) -> "
        f"{len(expanded.rows)} movement row(s), "
        f"{len(expanded.assumptions)} assumption(s)"
    )

    selected = [
        period
        for period in config.PERIODS
        if args.period == "all" or period[0] == args.period
    ]
    # The explicit comparison baseline: default unregulated (no signal or
    # officer), whatever the map says the junction is.
    baseline = baseline_from_request(args.baseline, args.baseline_greens)

    print("ANDAR simulator - per-period optimization (simulated estimates)")
    print(f"junction: {junction_id}   demand: {args.csv} ({counts.format})")
    print(f"seeds: {', '.join(str(seed) for seed in config.SEEDS)}")
    print(f"baseline: {baseline.mode}")
    if args.cycle is not None:
        print(f"operator cycle: {args.cycle} s (split by demand, never changed)")
    print(
        f"operator minimum hold: "
        f"{args.min_hold if args.min_hold is not None else config.MIN_HOLD_S} s per phase"
    )

    results = []
    _log(f"[3/4] optimizing {len(selected)} period(s)")
    with RunCache() as cache:
        for period in selected:
            _log(f"  period {period[0]} ({period[1]} {period[2]}-{period[3]})")
            result = optimize_period(
                net_path,
                out_dir / "plain" / "base",
                junction_id,
                expanded.rows,
                period,
                config,
                cache,
                demand_format=counts.format,
                assumptions=expanded.assumptions,
                fixed_cycle_s=args.cycle,
                min_hold_s=args.min_hold,
                baseline=baseline,
            )
            results.append(result)
            for line in _report(result):
                print(line)

    _log("[4/4] writing results.json")
    payload = {
        "generated": datetime.now().isoformat(timespec="seconds"),
        "inputs": {
            "osm": str(args.osm),
            "csv": str(args.csv),
            "junction": junction_id,
            "demand_format": counts.format,
            "seeds": list(config.SEEDS),
            "fixed_cycle_s": args.cycle,
            "baseline": {
                "mode": args.baseline,
                "greens": args.baseline_greens,
            },
            "min_hold_s": (
                args.min_hold
                if args.min_hold is not None
                else config.MIN_HOLD_S
            ),
            "assume_ph_mix": bool(args.ph_mix),
        },
        "periods": [result_for_json(result) for result in results],
    }
    results_path = out_dir / "results.json"
    results_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    complete = sum(1 for result in results if result["status"] == "complete")
    skipped = len(results) - complete
    print("")
    print(f"wrote {results_path}")
    print(
        f"periods complete: {complete}, skipped: {skipped} "
        "(skipped periods were reported above, not filled in)"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Command-line interface (defaults per docs/tasks/phase-2.md Task 2.13)."""
    parser = argparse.ArgumentParser(
        description=(
            "Optimize a single-approach phase plan per time-of-day period from "
            "traffic counts. Results are simulated estimates, not field "
            "measurements."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--osm", default=str(DEFAULT_OSM), help="OSM file to import")
    parser.add_argument("--csv", default=str(DEFAULT_CSV), help="traffic-count CSV")
    parser.add_argument(
        "--period",
        default="all",
        choices=["all"] + [period[0] for period in config.PERIODS],
        help="one period id, or all of them",
    )
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="output directory")
    parser.add_argument(
        "--seeds",
        type=int,
        nargs="+",
        default=list(config.SEEDS),
        help="SUMO seeds every scenario is evaluated on (fixed seeds reproduce runs)",
    )
    parser.add_argument(
        "--ph-mix",
        action="store_true",
        help=(
            "split simple counts into an assumed PH vehicle mix instead of "
            "simulating every counted vehicle as 'car' (GUESS — see "
            "docs/assumptions.md)"
        ),
    )
    parser.add_argument(
        "--cycle",
        type=int,
        default=None,
        help=(
            "operator-set cycle in seconds (e.g. 180): Webster only splits it, "
            "and every candidate keeps it; out-of-range values are refused"
        ),
    )
    parser.add_argument(
        "--min-hold",
        type=int,
        default=None,
        help=(
            "minimum seconds each phase is held (default config.MIN_HOLD_S = "
            f"{config.MIN_HOLD_S}); allowed {config.MIN_HOLD_MIN}-"
            f"{config.MIN_HOLD_MAX}, out-of-range values are refused"
        ),
    )
    parser.add_argument(
        "--baseline",
        default=BASELINE_MODES[0],
        choices=list(BASELINE_MODES),
        help=(
            "what the recommended plan is compared with: 'unregulated' (no "
            "signal or officer, the default), 'imported' (the net as imported) "
            "or 'entered' (your current greens, via --baseline-greens)"
        ),
    )
    parser.add_argument(
        "--baseline-greens",
        type=int,
        nargs="+",
        default=None,
        help=(
            "your current green per phase, in the phase plan's order (seconds, "
            "1-120 each); only used with --baseline entered"
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Parse `argv` (default: sys.argv) and run the pipeline."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.seeds:
        _log("ERROR: --seeds needs at least one seed; a score with no run behind it is not a result")
        return 2
    if any(seed < 0 for seed in args.seeds):
        _log(f"ERROR: seeds must be non-negative, got {args.seeds}")
        return 2

    if args.cycle is not None and not (
        config.MIN_CYCLE_S <= args.cycle <= config.MAX_CYCLE_S
    ):
        # Refused, never clamped: the operator chose this cycle deliberately.
        _log(
            f"ERROR: operator cycle {args.cycle} s is outside the allowed "
            f"{config.MIN_CYCLE_S}-{config.MAX_CYCLE_S} s range "
            "(config.MIN_CYCLE_S..MAX_CYCLE_S). It is not silently clamped — "
            "choose a cycle inside that range"
        )
        return 1

    if args.min_hold is not None and not (
        config.MIN_HOLD_MIN <= args.min_hold <= config.MIN_HOLD_MAX
    ):
        # Refused, never clamped: the operator chose this hold deliberately.
        _log(
            f"ERROR: minimum hold {args.min_hold} s is outside the allowed "
            f"{config.MIN_HOLD_MIN}-{config.MIN_HOLD_MAX} s range. It is not "
            "silently clamped — choose a hold inside that range"
        )
        return 1

    # `optimize_period` reads the seeds from the config module (Task 2.13's
    # signature); this CLI is the one place that may override that single source
    # of truth for its own process, and it prints the seeds it used.
    config.SEEDS = list(args.seeds)

    try:
        return run(args)
    except (SumoError, SimRunError, FlowBuildError, ValueError, RuntimeError) as exc:
        # Expected failures (bad input, SUMO error, missing SUMO_HOME) get a
        # one-line message instead of a traceback; nothing is hidden.
        _log(f"ERROR: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
