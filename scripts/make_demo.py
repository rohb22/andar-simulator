"""Build the committed pre-computed demo set (Phase 5, Task 5.3).

    .venv\\Scripts\\python.exe scripts\\make_demo.py

AGENTS.md §11 requires 2-3 fully computed demo projects shipped with the
frontend, so the app stays browsable while the backend is offline or asleep.
This script produces them from the committed fixture and writes:

    data/demo/index.json                         the list the DemoList renders
    data/demo/<slug>/project.json                GET /projects/{id} body
    data/demo/<slug>/network.json                GET /projects/{id}/network body
    data/demo/<slug>/demand.json                 GET /projects/{id}/demand body
    data/demo/<slug>/results.json                results list + newest payload
    data/demo/<slug>/plans.json                  GET /projects/{id}/plans body
    frontend/public/demo/...                     an exact copy for the build

The payload shapes are the live API's, produced by importing the same
builders (never by re-implementing them):

* network geometry — ``app.api.network.build_network`` (Task 3.4);
* demand summary — ``app.demand.csv_parse`` + ``app.demand.expand`` +
  ``app.api.demand._periods_of`` + the ``DemandSummary`` model (Task 3.6);
* optimization — ``app.optimize.optimizer.optimize_period`` through the same
  run cache the CLI and the jobs use (Tasks 2.13/2.11), then
  ``app.plans.generate.plans_payload`` (Task 2.14);
* the optimize payload/plans envelope — the same assembly as
  ``app.api.jobs._build_optimize_fn`` and ``app.api.results.get_plans``.

Three projects, all **synthetic** (AGENTS.md §2.4: never fake realism):

1. ``fixture-crossing`` — the committed fixture as imported (a priority
   junction), with the full-format counts covering all four periods. The
   resulting plans are enforcer plans (hold one approach at a time).
2. ``fixture-crossing-signalized`` — the same fixture with the junction type
   edited to ``traffic_light`` in a scratch copy (the committed base and its
   OSM file are never modified), same counts. The plans are signalized timing.
3. ``fixture-simple-counts`` — the fixture as imported with the simple
   approach-only counts, so the assumed turn split and the all-cars class mix
   are visible in the demand summary and in every plan.

Every JSON file carries the synthetic-data stamp. The three project JSON
files remain byte-compatible with the API types (``project.source`` keeps its
contract value ``"osm_file"``); the stamp is an ADDITIVE top-level
``"source"`` field, which the demo loader ignores.

The script is re-runnable: it wipes and rewrites both output trees. Inputs and
seeds are fixed, so the simulated numbers reproduce; the only fields that move
between runs are the honest generation timestamps (``generated_at``) and the
measured ``wall_time_s``. Nothing result-bearing is random.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
# Backend modules are imported, not re-implemented (the Phase-2/3 rule).
sys.path.insert(0, str(REPO_ROOT / "backend"))
# Sibling scripts folder, for the junction picker shared with run_headless.py.
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from app import config  # noqa: E402
from app.api.demand import DemandSummary, _periods_of  # noqa: E402
from app.api.jobs import _no_data_message  # noqa: E402
from app.api.network import build_network  # noqa: E402
from app.api.results import PLANS_NOTE  # noqa: E402
from app.demand.csv_parse import parse_counts  # noqa: E402
from app.demand.expand import expand_counts  # noqa: E402
from app.optimize.cache import RunCache  # noqa: E402
from app.optimize.optimizer import (  # noqa: E402
    normalise_net_for_cache,
    optimize_period,
)
from app.plans.generate import OBJECTIVE_TEXT, plans_payload  # noqa: E402
from app.sim.build_net import build_from_osm, rebuild_from_plain  # noqa: E402
from app.sim.netedit import set_junction_type  # noqa: E402
from app.sim.network import junction_approaches, load_net  # noqa: E402
from run_headless import pick_junction  # noqa: E402

# --- Inputs and output roots -------------------------------------------------

FIXTURES_DIR = config.REPO_ROOT / "backend" / "tests" / "fixtures"
DEMO_OSM = FIXTURES_DIR / "crossing.osm.xml"

# Output trees: committed data copy plus the copy Vite serves from public/.
DEMO_DIR = config.DEMO_DIR
PUBLIC_DEMO_DIR = config.REPO_ROOT / "frontend" / "public" / "demo"
# Scratch network builds stay under the gitignored data/ tree (AGENTS.md §14).
BUILD_ROOT = config.TMP_DIR / "demo-build"

# AGENTS.md §2.4: every demo payload says the counts are synthetic.
DEMO_SOURCE = "sample data (synthetic) — for demonstration only"

# The demo snapshot's project creation stamp. Fixed so a re-run rewrites the
# same project.json; it records when the demo set was authored, not a live run.
DEMO_CREATED_AT = "2026-12-07T00:00:00+00:00"

# Initial network version (no edits stored on top of the base net).
NETWORK_VERSION = 1


@dataclass(frozen=True)
class DemoSpec:
    """One demo project: its slug, the name the UI shows, and its inputs."""

    slug: str
    name: str
    csv: Path
    # Junction type edit applied to the scratch copy, or None for "as imported".
    junction_type: str | None


DEMOS: tuple[DemoSpec, ...] = (
    DemoSpec(
        slug="fixture-crossing",
        name="Crossing fixture — priority junction (enforcer plan)",
        csv=FIXTURES_DIR / "counts_full.csv",
        junction_type=None,
    ),
    DemoSpec(
        slug="fixture-crossing-signalized",
        name="Crossing fixture — signalized variant",
        csv=FIXTURES_DIR / "counts_full.csv",
        junction_type="traffic_light",
    ),
    DemoSpec(
        slug="fixture-simple-counts",
        name="Crossing fixture — simple approach counts",
        csv=FIXTURES_DIR / "demand_simple_approach.csv",
        junction_type=None,
    ),
)


# --- Small helpers -----------------------------------------------------------


def _log(message: str) -> None:
    """Progress goes to stdout: this script's whole output is a build report."""
    print(message)


def _write_json(path: Path, payload: dict) -> Path:
    """Write one demo artefact as UTF-8/LF, like every API payload on disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return path


def _id(prefix: str, slug: str) -> str:
    """A stable ``p_<8hex>`` / ``j_<8hex>`` id derived from the slug."""
    return f"{prefix}_{hashlib.sha256(slug.encode('utf-8')).hexdigest()[:8]}"


def _reset_dir(path: Path) -> None:
    """Remove and recreate a generated output directory (never a source tree)."""
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)


# --- Pipeline stages ---------------------------------------------------------


def _build_network(spec: DemoSpec) -> tuple[Path, Path, str, int]:
    """Build the project's net in scratch space; return net, plain prefix, junction.

    The junction type edit (if any) is applied by ``app.sim.netedit`` to a
    workdir COPY of the plain base; the committed OSM file and the fixture
    itself are only read.
    """
    workdir = BUILD_ROOT / spec.slug
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)

    plain_prefix = workdir / "plain" / "base"
    net_path = build_from_osm(DEMO_OSM, workdir / "net", plain_prefix)
    junction_id, incoming = pick_junction(load_net(net_path))

    if spec.junction_type is not None:
        notes = set_junction_type(
            plain_prefix, junction_id, spec.junction_type, workdir / "junction-type"
        )
        for note in notes:
            _log(f"    netedit: {note}")
        # netedit patched the plain copy; rebuild the net from that copy.
        rebuild_from_plain(plain_prefix, net_path)

    # Stable bytes across rebuilds, so the shared run cache recognises a repeat
    # (AGENTS.md §11; the same call the CLI/jobs make).
    normalise_net_for_cache(net_path)
    return net_path, plain_prefix, junction_id, incoming


def _demand_summary(spec: DemoSpec, net, junction_id: str):
    """Parse+expand the counts and build the API's `DemandSummary` body.

    Mirrors ``app.api.demand._process_upload`` without its persistence: the
    payload is the same object the upload endpoint returns.
    """
    counts = parse_counts(spec.csv.read_text(encoding="utf-8"))
    if not counts.ok:
        rows = ", ".join(
            f"line {error.row}: {error.code}" for error in counts.errors
        )
        raise SystemExit(f"{spec.csv} failed validation: {rows}")

    labels = [
        approach.label for approach in junction_approaches(net, junction_id)
    ]
    expanded = expand_counts(counts, labels)
    summary = DemandSummary.model_validate(
        {
            "valid": True,
            "errors": [],
            "intersection_id": counts.intersection_id,
            "format": counts.format,
            "classes_present": counts.classes_present,
            "periods": _periods_of(counts),
            "assumptions": [asdict(item) for item in expanded.assumptions],
            "notes": counts.notes,
        }
    )
    return counts, expanded, summary


def _optimize(
    spec: DemoSpec,
    net_path: Path,
    plain_prefix: Path,
    junction_id: str,
    counts,
    expanded,
    periods: list[dict],
) -> tuple[dict, dict]:
    """Run the optimizer per period; return ``(optimize_payload, plans_payload)``.

    The loop is the one ``app.api.jobs._build_optimize_fn`` runs: a period the
    summary marks ``no_data`` is skipped with the AGENTS.md §7 message, never
    simulated; a complete period goes through ``optimize_period`` on the shared
    ``data/cache.db``. The envelopes are assembled exactly as the API does.
    """
    period_by_id = {period[0]: period for period in config.PERIODS}
    raw_results: list[dict] = []
    skipped: list[dict] = []
    started = time.perf_counter()

    with RunCache() as cache:
        for period in periods:
            period_id = period["id"]
            if period["status"] != "complete":
                skipped.append(
                    {"id": period_id, "message": _no_data_message(period_id, period)}
                )
                _log(f"    {period_id}: skipped (no data)")
                continue

            result = optimize_period(
                net_path,
                plain_prefix,
                junction_id,
                expanded.rows,
                period_by_id[period_id],
                config,
                cache,
                demand_format=counts.format,
                assumptions=expanded.assumptions,
            )
            raw_results.append(result)
            if result.get("status") != "complete":
                skipped.append(
                    {
                        "id": period_id,
                        "message": result.get(
                            "message", f"period {period_id} produced no plan"
                        ),
                    }
                )
                _log(f"    {period_id}: no plan ({result.get('status')})")
                continue

            kind = (
                "enforcer" if result["after"]["label"] == "enforcer" else "signalized"
            )
            _log(
                f"    {period_id}: {kind} plan, "
                f"{result['candidates_evaluated']} candidates, "
                f"{result['cache_hits']} cache hit(s), "
                f"delay {result['before']['metrics_mean']['avg_delay_s']:.1f} -> "
                f"{result['after']['metrics_mean']['avg_delay_s']:.1f} s"
            )

    plans_doc = plans_payload(raw_results, spec.name)
    wall_time_s = round(time.perf_counter() - started, 1)
    optimize_payload = {
        "periods": plans_doc["plans"],
        "skipped_periods": skipped,
        "cache_hits": sum(
            int(result.get("cache_hits", 0)) for result in raw_results
        ),
        "wall_time_s": wall_time_s,
        "objective": OBJECTIVE_TEXT,
        "weights": dict(config.SCORE_WEIGHTS),
    }
    return optimize_payload, plans_doc


# --- One project -------------------------------------------------------------


def _build_project(spec: DemoSpec) -> tuple[dict, list[Path]]:
    """Build every JSON file of one demo project; return its index entry + paths."""
    _log(f"[{spec.slug}] {spec.name}")
    net_path, plain_prefix, junction_id, incoming = _build_network(spec)
    _log(f"  junction {junction_id!r} ({incoming} incoming edge(s))")

    net = load_net(net_path)
    counts, expanded, summary = _demand_summary(spec, net, junction_id)
    _log(
        f"  demand: {counts.format}, {len(counts.rows)} uploaded row(s), "
        f"{len(summary.periods)} period(s), "
        f"{len(expanded.assumptions)} assumption(s)"
    )

    network_doc = {
        "source": DEMO_SOURCE,
        **build_network(net, junction_id, NETWORK_VERSION).model_dump(
            mode="json", exclude_none=True
        ),
    }
    demand_doc = {
        "source": DEMO_SOURCE,
        "demand": summary.model_dump(mode="json"),
        # GET /projects/{id}/demand carries the mapping the upload used; these
        # demos used the CSV labels as-is.
        "approach_map": {},
    }

    periods = summary.model_dump(mode="json")["periods"]
    optimize_payload, plans_doc = _optimize(
        spec, net_path, plain_prefix, junction_id, counts, expanded, periods
    )

    project = {
        "id": _id("p", spec.slug),
        "name": spec.name,
        "source": "osm_file",
        "created_at": DEMO_CREATED_AT,
        "junction_id": junction_id,
        "status": "demand_ready",
    }
    project_doc = {"source": DEMO_SOURCE, "project": project}

    result_id = _id("j", spec.slug)
    results_doc = {
        "source": DEMO_SOURCE,
        "results": [
            {
                "id": result_id,
                "kind": "optimize",
                "created_at": plans_doc["generated_at"],
                "periods": [
                    plan["period_id"] for plan in optimize_payload["periods"]
                ],
            }
        ],
        "latest": optimize_payload,
    }
    plans_response = {
        "source": DEMO_SOURCE,
        "generated_at": plans_doc["generated_at"],
        "plans": plans_doc["plans"],
        "note": PLANS_NOTE,
    }

    folder = DEMO_DIR / spec.slug
    written = [
        _write_json(folder / "project.json", project_doc),
        _write_json(folder / "network.json", network_doc),
        _write_json(folder / "demand.json", demand_doc),
        _write_json(folder / "results.json", results_doc),
        _write_json(folder / "plans.json", plans_response),
    ]
    return {"slug": spec.slug, "project": project}, written


# --- Entry point -------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    """Build all demo projects, the index, and the frontend copy."""
    parser = argparse.ArgumentParser(
        description=(
            "Generate the pre-computed demo set (synthetic counts) under "
            "data/demo/ and frontend/public/demo/."
        )
    )
    parser.parse_args(argv)

    started = time.perf_counter()
    _reset_dir(DEMO_DIR)

    index_entries: list[dict] = []
    written: list[Path] = []
    for spec in DEMOS:
        entry, paths = _build_project(spec)
        index_entries.append(entry)
        written.extend(paths)

    index_doc = {"source": DEMO_SOURCE, "projects": index_entries}
    written.append(_write_json(DEMO_DIR / "index.json", index_doc))

    # The static build serves public/demo verbatim; ship an exact copy.
    if PUBLIC_DEMO_DIR.exists():
        shutil.rmtree(PUBLIC_DEMO_DIR)
    shutil.copytree(DEMO_DIR, PUBLIC_DEMO_DIR)

    elapsed = time.perf_counter() - started
    _log("")
    for path in written:
        _log(f"wrote {path.relative_to(REPO_ROOT).as_posix()}")
    _log(
        f"copied {len(written)} file(s) to "
        f"{PUBLIC_DEMO_DIR.relative_to(REPO_ROOT).as_posix()}/"
    )
    _log(
        f"done: {len(DEMOS)} demo project(s) in {elapsed:.1f} s "
        f"(counts are synthetic: {DEMO_SOURCE})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
