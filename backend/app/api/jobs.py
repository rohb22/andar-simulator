"""Simulate/optimize jobs and polling: `POST .../simulate`, `POST .../optimize`,
`GET /jobs/{job_id}` (Phase 3 Task 3.7).

The endpoints only validate the request and build the job function; the work
itself runs in `app.jobs.runner`'s thread pool and reports through the `jobs`
table, so a long optimization never blocks the event loop (AGENTS.md §3: no
Celery/Redis, `concurrent.futures` is enough).

Both job functions re-derive their inputs from what the project stored, never
from the request:

* demand — ``demand/counts.json`` is expanded again with the *stored*
  ``upload_meta.json`` (approach map, turn split, PH mix, unit). The expansion is
  deterministic, so this reproduces the upload exactly (Task 2.3's largest
  remainder rule), and a later change to the uploaded counts cannot be half
  applied to an old job.
* network — ``net/net.net.xml``, normalised with Phase 2's
  ``normalise_net_for_cache`` so the run cache (``<data_root>/cache.db``) can
  recognise a run of the same network that the CLI already simulated
  (AGENTS.md §11).

The optimize job also keeps the raw per-period optimizer dicts in the results
file (``raw``) next to the contract payload, so the later results/plans
endpoints (Task 3.8) can replay exactly what was computed.

Nothing is invented: a period the stored summary marks ``no_data`` is never
simulated — it is listed in ``skipped_periods`` with the AGENTS.md §7 message
(``POST /simulate`` refuses it upfront with ``409 PRECONDITION`` instead, because
a single-period request cannot return a plan-less result). An operator-set cycle
outside ``config.MIN_CYCLE_S..MAX_CYCLE_S`` is refused with ``400 VALIDATION``,
never clamped (Task 2.6/2.13 rule). An operator minimum hold outside
``MIN_HOLD_MIN..MIN_HOLD_MAX``, or one that cannot fit the phase count inside the
requested/maximum cycle, is refused the same way with a plain message.

Job functions hold one process-wide simulation lock (``_sim_lock``): jobs still
get their own worker thread, but only one SUMO workload runs at a time, because
the Phase-2 evaluator's scratch run folders do not include the project id.
"""

from __future__ import annotations

import json
import math
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app import config as cfg
from app import db
from app.api.demand import (
    curated_turns,
    demand_arms,
    resolve_counts_approaches,
)
from app.api.projects import _db_path, _net_path, _project_dir
from app.demand.expand import expand_counts
from app.demand.flows import _covered_seconds, build_period_flows
from app.demand.store import demand_dir, load_counts, period_for_bin
from app.jobs import runner as job_runner
from app.jobs.runner import JobResult
from app.models.errors import CODE_NOT_FOUND, CODE_VALIDATION, error_response
from app.optimize.cache import RunCache
from app.optimize.evaluate import (
    _metrics_mean,
    _sim_pairs_mean,
    _sample_std,
    evaluate_plan,
)
from app.optimize.optimizer import (
    _load_phase_plan,
    _validation as period_validation,
    curation_for_project,
    effective_junction_id,
    normalise_net_for_cache,
    optimize_period,
    result_for_json,
)
from app.optimize.baseline import (
    BASELINE_ENTERED,
    Baseline,
    baseline_from_request,
    before_scenario,
    check_entered_greens,
)
from app.plans.generate import OBJECTIVE_TEXT, plans_payload
from app.sim.curation import (
    arm_token_map,
    intersection_path,
    load_or_default,
    movements as curated_movements,
)
from app.sim.network import load_net
from app.sim.vtypes import write_vtypes

router = APIRouter()

# Envelope codes this router raises itself (docs/api.md, "Error envelope").
CODE_PRECONDITION = "PRECONDITION"
CODE_JOB_RUNNING = "JOB_RUNNING"

# docs/api.md: `seeds` defaults to the config list and is capped at 5. This is a
# contract limit, not a model parameter, so it stays next to the endpoint.
SEEDS_MAX = 5

# File names inside `<project>/demand/` (written by Task 3.6).
UPLOAD_META = "upload_meta.json"
SUMMARY_JSON = "summary.json"

# Plain-language precondition messages.
MESSAGE_NOT_READY = (
    "the project is not ready to run: a built network plus a validated demand "
    "upload are required (POST /projects, then POST /projects/{id}/demand)"
)

# One simulation workload at a time. Two reasons: it keeps the SUMO/CPU load
# bounded on the free deployment (AGENTS.md §11), and it is required for
# correctness — the Phase-2 evaluator writes each run's SUMO output to
# ``config.TMP_DIR/eval/<scenario label>_seed<seed>``, a path that carries no
# project id, so two jobs running at once would overwrite each other's run files.
# Jobs still occupy their own worker thread, so the API remains responsive while
# the first one owns the lock.
_sim_lock = threading.Lock()


# --- Schemas (docs/api.md "Core schemas") -----------------------------------


class SimulateBody(BaseModel):
    """Body of `POST /projects/{id}/simulate`; `scenario` is optional."""

    period_id: str = Field(min_length=1)
    # Only the "current network as-is" scenario exists today (docs/api.md).
    scenario: Literal["before"] | None = None


class BaselineBody(BaseModel):
    """What `POST /optimize` compares the recommended plan with.

    ``mode`` is validated by the endpoint (not a `Literal`) so a bad value gets
    the shared `400 VALIDATION` envelope with a plain message. ``greens`` is
    only used by ``"entered"``: one green per derived phase, seconds.
    """

    mode: str = "unregulated"
    greens: list[int] | None = None


class OptimizeBody(BaseModel):
    """Body of `POST /projects/{id}/optimize`; every field is optional."""

    periods: list[str] | None = None
    seeds: int | None = None
    cycle_s: int | None = None
    period_cycles: dict[str, int] | None = None
    # Operator clamp: the shortest hold each phase may get, seconds. Out of
    # config.MIN_HOLD_MIN..MIN_HOLD_MAX is refused with 400, never clamped.
    min_hold_s: int | None = None
    # Omitted = the server default, "unregulated" (no signal or officer).
    baseline: BaselineBody | None = None


class Job(BaseModel):
    """One job row plus its inlined result (docs/api.md `Job`)."""

    id: str
    kind: Literal["simulate", "optimize"]
    project_id: str
    status: Literal["queued", "running", "done", "failed"]
    progress: int
    step: str | None = None
    error: dict | None = None
    result: dict | None = None
    created_at: datetime
    updated_at: datetime


# --- Small readers ----------------------------------------------------------


def _read_json(path: Path) -> dict | None:
    """The stored JSON object, or ``None`` when the file does not exist."""
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _stored_summary(project_id: str) -> dict | None:
    """The `DemandSummary` the upload returned (Task 3.6's `summary.json`)."""
    return _read_json(demand_dir(_project_dir(project_id)) / SUMMARY_JSON)


def _stored_meta(project_id: str) -> dict:
    """The upload's mapping/assumption choices (Task 3.6's `upload_meta.json`)."""
    return _read_json(demand_dir(_project_dir(project_id)) / UPLOAD_META) or {}


def _cache_path() -> Path:
    """The run cache that belongs to the active data root (AGENTS.md §11).

    ``ANDAR_DATA_DIR`` therefore isolates tests from the real ``data/cache.db``.
    """
    return job_runner.data_root() / "cache.db"


def _period_tuple(period_id: str) -> tuple:
    """The configured ``config.PERIODS`` entry for one id."""
    for period in cfg.PERIODS:
        if period[0] == period_id:
            return period
    raise ValueError(f"unknown period id {period_id!r}")  # callers validate first


def _period_bounds() -> str:
    """``"45-240 s"`` — the allowed operator-cycle range, for error messages."""
    return f"{cfg.MIN_CYCLE_S}-{cfg.MAX_CYCLE_S} s"


def _job_payload(row: dict) -> dict:
    """The contract's `Job` shape from a stored row (+ the inlined result)."""
    return {
        "id": row["id"],
        "kind": row["kind"],
        "project_id": row["project_id"],
        "status": row["status"],
        "progress": row["progress"],
        "step": row["step"],
        "error": json.loads(row["error_json"]) if row.get("error_json") else None,
        "result": job_runner.inline_result(row),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


# --- Shared request checks --------------------------------------------------


def _invalid(message: str, details: list[str] | None = None):
    """`400 VALIDATION` in the shared envelope."""
    return error_response(400, CODE_VALIDATION, message, details)


def _not_found(project_id: str):
    """`404 NOT_FOUND` for an unknown project id."""
    return error_response(
        404, CODE_NOT_FOUND, f"no project has the id {project_id!r}"
    )


def _not_ready(project: dict, project_id: str):
    """`409 PRECONDITION` unless the network and the demand are both usable."""
    summary = _stored_summary(project_id)
    if (
        project.get("status") != "demand_ready"
        or project.get("junction_id") is None
        or not _net_path(project_id).is_file()
        or summary is None
    ):
        return error_response(409, CODE_PRECONDITION, MESSAGE_NOT_READY)
    return None


def _job_running(conflict: job_runner.JobConflict):
    """`409 JOB_RUNNING`, naming the job that is already active."""
    job = conflict.job
    return error_response(
        409,
        CODE_JOB_RUNNING,
        f"another job is already {job['status']} for this project",
        [f"active job: {job['id']} ({job['kind']}, {job['status']})"],
    )


def _clean_periods(requested: list[str] | None, summary: dict) -> tuple[list[str], str | None]:
    """Validate and de-duplicate requested period ids, preserving order.

    ``None`` means "every period the summary knows about" (docs/api.md): the
    complete ones are optimized and the ``no_data`` ones are reported in
    ``skipped_periods`` — that is why the default cannot be "complete periods
    only", which would make the skip list unreachable. Returns
    ``(ids, error_message)``.
    """
    known = [period[0] for period in cfg.PERIODS]
    if requested is None:
        stored = [period["id"] for period in summary.get("periods", [])]
        # Configured order, so a result lists periods in the documented order
        # even if the stored summary was written by an older config.
        requested = [period_id for period_id in known if period_id in stored]
    unknown = [period_id for period_id in requested if period_id not in known]
    if unknown:
        return [], (
            "unknown period id(s) "
            + ", ".join(repr(period_id) for period_id in unknown)
            + f"; valid ids are: {', '.join(known)}"
        )
    cleaned: list[str] = []
    for period_id in requested:
        if period_id not in cleaned:
            cleaned.append(period_id)
    return cleaned, None


def _cycle_checks(
    cycle_s: int | None, period_cycles: dict[str, int] | None
) -> str | None:
    """Refuse an out-of-range operator cycle plainly — never clamp it.

    Returns an error message, or ``None`` when every value is usable.
    """
    known = [period[0] for period in cfg.PERIODS]
    per_period = dict(period_cycles or {})
    unknown = [period_id for period_id in per_period if period_id not in known]
    if unknown:
        return (
            "period_cycles names unknown period id(s) "
            + ", ".join(repr(period_id) for period_id in sorted(unknown))
            + f"; valid ids are: {', '.join(known)}"
        )
    values = ([("cycle_s", cycle_s)] if cycle_s is not None else []) + [
        (f"period_cycles[{period_id!r}]", value)
        for period_id, value in per_period.items()
    ]
    for label, value in values:
        if not cfg.MIN_CYCLE_S <= value <= cfg.MAX_CYCLE_S:
            return (
                f"{label} = {value} s is outside the allowed {_period_bounds()} "
                f"range (config.MIN_CYCLE_S..MAX_CYCLE_S). It is not silently "
                "clamped — choose a cycle inside that range"
            )
    return None


def _phase_count(project: dict, project_id: str) -> int:
    """How many single-approach phases the project's plan has (for feasibility).

    The same plan the optimizer will split: the stored ``net/phases.json`` or
    the per-approach default derived from the curation. Read here so an
    infeasible minimum hold is a ``400`` before a job is queued, exactly like an
    out-of-range cycle.
    """
    net_path = _net_path(project_id)
    net = load_net(net_path)
    junction_id = effective_junction_id(project, net)
    document, _arms, _tokens = curation_for_project(net, net_path, junction_id)
    return len(_load_phase_plan(net, junction_id, net_path, document).phases)


def _hold_checks(
    min_hold_s: int | None,
    cycle_s: int | None,
    period_cycles: dict[str, int],
    requested: list[str],
    phase_count: int,
) -> str | None:
    """Refuse an unusable minimum hold plainly — never clamp it.

    Two rules: the hold must be inside ``MIN_HOLD_MIN..MIN_HOLD_MAX``, and
    ``K × (hold + clearance)`` must fit the cycle the period will actually run
    (the operator's fixed cycle when given, otherwise ``MAX_CYCLE_S``). Returns
    an error message, or ``None`` when every requested period is feasible.
    """
    if min_hold_s is None:
        return None
    if not cfg.MIN_HOLD_MIN <= min_hold_s <= cfg.MIN_HOLD_MAX:
        return (
            f"min_hold_s = {min_hold_s} s is outside the allowed "
            f"{cfg.MIN_HOLD_MIN}-{cfg.MIN_HOLD_MAX} s range. It is not silently "
            "clamped — choose a hold inside that range"
        )

    clearance_s = cfg.YELLOW_S + cfg.ALL_RED_S
    need_s = math.ceil(phase_count * (min_hold_s + clearance_s))
    for period_id in requested:
        fixed = period_cycles.get(period_id, cycle_s)
        limit = cfg.MAX_CYCLE_S if fixed is None else min(fixed, cfg.MAX_CYCLE_S)
        if need_s > limit:
            return (
                f"minimum hold {min_hold_s} s does not fit {phase_count} phases "
                f"within a {int(limit)} s cycle — lower the hold or raise the cycle"
            )
    return None


def _baseline_checks(
    body: "BaselineBody | None", phase_count
) -> tuple[Baseline, str | None]:
    """The baseline to run, or a plain error message (-> `400 VALIDATION`).

    ``None`` means the server default (`"unregulated"`), so the request need not
    carry the field. `phase_count` is only called for ``"entered"``, whose greens
    must match the derived phase plan one for one.
    """
    if body is None:
        return Baseline(), None
    try:
        baseline = baseline_from_request(body.mode, body.greens)
    except ValueError as error:
        return Baseline(), str(error)
    if baseline.mode == BASELINE_ENTERED:
        try:
            check_entered_greens(baseline, phase_count())
        except ValueError as error:
            return Baseline(), str(error)
    return baseline, None


def _seed_checks(seeds: int | None) -> tuple[list[int], str | None]:
    """The seed list to simulate, or an error message; never silently clamped.

    The configured ``config.SEEDS`` are the reproducible seed set. A request may
    ask for fewer of them (1..min(5, len(SEEDS))); asking for more cannot be
    honoured without inventing seeds, so it is refused instead.
    """
    if seeds is None:
        return list(cfg.SEEDS), None
    available = min(SEEDS_MAX, len(cfg.SEEDS))
    if not 1 <= seeds <= available:
        return [], (
            f"seeds = {seeds} is not usable: this deployment has "
            f"{len(cfg.SEEDS)} fixed seed(s) and the contract caps the request at "
            f"{SEEDS_MAX}; choose 1..{available}"
        )
    return list(cfg.SEEDS[:seeds]), None


# --- Demand inputs (job time) -----------------------------------------------


def _expanded_demand(project: dict, net) -> tuple[object, dict, object, dict, list]:
    """Re-expand the stored counts with the stored upload choices.

    Returns ``(counts, meta, expanded, approach_edges, movements)``. ``counts``
    is the Task 2.2 `CountsResult` (format included, which decides the GEH
    granularity); the expansion is the Task 2.3 one, exactly as the upload did
    it, but restricted to the curated intersection (Task C.2): approach names
    resolve like the upload's, and excluded/internal edges never enter a flow.
    """
    project_id = project["id"]
    counts = load_counts(_project_dir(project_id))
    if counts is None:  # cannot happen behind the precondition; be loud if it does
        raise ValueError(
            f"project {project_id!r} has no stored counts; upload the demand CSV again"
        )
    meta = _stored_meta(project_id)
    document = load_or_default(
        intersection_path(_project_dir(project_id)),
        net,
        center_junctions=project["junction_id"],
    )
    arm_list, tokens = demand_arms(document, net)
    resolve_counts_approaches(counts, document, net, meta.get("approach_map") or {})
    expanded = expand_counts(
        counts,
        [tokens[arm.edge_id] for arm in arm_list],
        turn_split=meta.get("turn_split"),
        assume_ph_mix=meta.get("assume_ph_mix"),
        counts_unit=meta.get("counts_unit") or "vehicles",
        # Same curated movement map the upload used: an excluded arm (or a
        # T-junction's missing through turn) never gains a fabricated flow.
        available_turns=curated_turns(document, net, tokens),
    )
    approach_edges = {tokens[arm.edge_id]: arm.edge_id for arm in arm_list}
    return counts, meta, expanded, approach_edges, curated_movements(document, net)


def _assigned_rows(rows: list, period_id: str) -> list:
    """The period's own rows (Task 2.2's whole-bin rule)."""
    return [
        row
        for row in rows
        if period_for_bin(row.time_start_s, row.time_end_s) == period_id
    ]


# --- Simulate job -----------------------------------------------------------


def _mean_by_approach(per_seed: list[dict], key: str) -> dict[str, float]:
    """Mean of a per-approach dict across the seeds that reported that approach.

    Averages only what the seeds actually produced: an approach absent from a
    seed is not read as zero (same rule as `evaluate._metrics_mean`, which
    refuses to average nested dicts rather than hide a missing key).
    """
    totals: dict[str, list[float]] = {}
    for metrics in per_seed:
        for approach, value in (metrics.get(key) or {}).items():
            totals.setdefault(approach, []).append(float(value))
    return {
        approach: sum(values) / len(values)
        for approach, values in sorted(totals.items())
    }


def _simulate_metrics(runs: list[dict], weights: dict) -> dict:
    """The contract's `Metrics` payload from the per-seed runs.

    Scalar terms come from the shared aggregation (``_metrics_mean``); the
    per-approach breakdowns are averaged across seeds; ``score`` is the mean
    objective across seeds. ``counts`` carries the simulated movement counts
    (``"N/T": vehicles``) that the GEH report was computed from, so a reader can
    check the validation without opening the raw run files.
    """
    per_seed = [run["metrics"] for run in runs]
    scalars = _metrics_mean(per_seed)
    scores = [float(run["score"]) for run in runs]
    counts = _sim_pairs_mean(per_seed) or {}
    return {
        **scalars,
        "avg_delay_per_approach": _mean_by_approach(per_seed, "avg_delay_per_approach"),
        "queue_per_approach": _mean_by_approach(per_seed, "queue_per_approach"),
        "warmup_s": cfg.WARMUP_S,
        "eval_s": cfg.EVAL_S,
        "seeds": [run["seed"] for run in runs],
        "score": sum(scores) / len(scores),
        "score_std": _sample_std(scores),
        "weights": dict(weights),
        "counts": {
            f"{approach}/{turn}": value
            for (approach, turn), value in sorted(counts.items())
        },
    }


def _build_simulate_fn(
    project: dict, period_summary: dict
) -> Callable[[job_runner.ProgressCallback], dict]:
    """The `POST /simulate` job body: one "before" run per seed, then GEH.

    The scenario is the current network with its existing (or absent) control —
    no plan is applied, so this is the reference the optimizer's candidates must
    beat (docs/api.md: `scenario` defaults to ``"before"``).
    """
    project_id = project["id"]
    period_id = period_summary["id"]

    def run(progress: job_runner.ProgressCallback) -> dict:
        # Serialise the SUMO workload across projects (see `_sim_lock`).
        with _sim_lock:
            return _run(progress)

    def _run(progress: job_runner.ProgressCallback) -> dict:
        project_dir = _project_dir(project_id)
        net_path = _net_path(project_id)
        # Stable net bytes across rebuilds, so the run cache recognises a repeat
        # of the same network (AGENTS.md §11; same call the CLI makes).
        normalise_net_for_cache(net_path)
        net = load_net(net_path)
        # The curation centre wins over the legacy project row (see
        # `effective_junction_id`); every scenario below acts on the junction a
        # human actually curated.
        junction_id = effective_junction_id(project, net)
        counts, _meta, expanded, approach_edges, curated_moves = _expanded_demand(
            project, net
        )
        period = _period_tuple(period_id)
        # Metrics and GEH are keyed by the same curated arm tokens the demand
        # rows carry, never by raw edge ids (curation is the canonical naming).
        document = load_or_default(
            intersection_path(project_dir), net, center_junctions=junction_id
        )
        approach_names = arm_token_map(net, document)

        # `runs/simulate/<period>`: overwritten by a repeat request, so scratch
        # output never accumulates inside the project (AGENTS.md §11).
        workdir = project_dir / "runs" / "simulate" / period_id
        routes_path = build_period_flows(
            net,
            junction_id,
            expanded.rows,
            period,
            cfg.WARMUP_S,
            cfg.EVAL_S,
            workdir / "flows.rou.xml",
            approach_map={},
            movements=curated_moves,
            approach_edges=approach_edges,
        )
        vtypes_path = write_vtypes(workdir / "vtypes.add.xml")

        scenario = before_scenario(net_path, junction_id)
        # Flows name vTypes; every run must load their definitions (see the
        # optimizer module docstring for the same, mandatory, ordering).
        scenario.additional_paths = [vtypes_path, *scenario.additional_paths]

        weights = dict(cfg.SCORE_WEIGHTS)
        end_s = cfg.WARMUP_S + cfg.EVAL_S
        runs: list[dict] = []
        with RunCache(_cache_path()) as cache:
            for index, seed in enumerate(cfg.SEEDS, start=1):
                runs.append(
                    evaluate_plan(
                        None,
                        scenario,
                        routes_path,
                        seed,
                        cfg.WARMUP_S,
                        cfg.EVAL_S,
                        end_s,
                        net_path,
                        junction_id,
                        weights,
                        cache=cache,
                        approach_names=approach_names,
                    )
                )
                progress(
                    round(100 * index / len(cfg.SEEDS)),
                    f"evaluating seed {seed} ({index}/{len(cfg.SEEDS)})",
                )

        assigned = _assigned_rows(expanded.rows, period_id)
        sim_pairs_mean = _sim_pairs_mean([run["metrics"] for run in runs])
        # Reuse the optimizer's GEH path: same granularity rule, same honest
        # "no_data" when the runner reported no movement counts (Task 2.12).
        validation = period_validation(
            assigned,
            {"sim_pairs_mean": sim_pairs_mean},
            counts.format,
            cfg.EVAL_S,
            _covered_seconds(assigned),
        )
        return {
            "period_id": period_id,
            "scenario": "before",
            "metrics": _simulate_metrics(runs, weights),
            "validation": validation,
        }

    return run


# --- Optimize job -----------------------------------------------------------


class _SeededConfig:
    """The config module with a request-specific seed list.

    ``optimize_period`` takes the config module as a parameter, so a job can use
    fewer seeds without mutating the process-wide ``config.SEEDS`` (which another
    project's job may be reading concurrently). Every other attribute is
    delegated unchanged.
    """

    def __init__(self, seeds: list[int]):
        self.SEEDS = list(seeds)

    def __getattr__(self, name: str):
        return getattr(cfg, name)


def _no_data_message(period_id: str, stored: dict | None) -> str:
    """The AGENTS.md §7 refusal for a period nobody counted."""
    if stored is None:
        return (
            f"no counts for period {period_id} — provide data "
            "(AGENTS §7: do not invent demand)"
        )
    return (
        f"no counts for period {period_id} ({stored.get('label', '')} "
        f"{stored.get('window', '')}) — provide data "
        "(AGENTS §7: do not invent demand)"
    )


def _build_optimize_fn(
    project: dict,
    summary: dict,
    requested: list[str],
    seeds: list[int],
    cycle_s: int | None,
    period_cycles: dict[str, int],
    min_hold_s: int | None = None,
    baseline: Baseline | None = None,
) -> Callable[[job_runner.ProgressCallback], JobResult]:
    """The `POST /optimize` job body: one plan per requested complete period."""
    project_id = project["id"]
    project_name = project["name"]
    plain_prefix = _project_dir(project_id) / "net" / "plain" / "base"
    periods_by_id = {period["id"]: period for period in summary.get("periods", [])}
    seeded_cfg = _SeededConfig(seeds)

    def run(progress: job_runner.ProgressCallback) -> JobResult:
        # Serialise the SUMO workload across projects (see `_sim_lock`).
        with _sim_lock:
            return _run(progress)

    def _run(progress: job_runner.ProgressCallback) -> JobResult:
        started = time.perf_counter()
        net_path = _net_path(project_id)
        normalise_net_for_cache(net_path)
        net = load_net(net_path)
        # Phases come from the curation, so TLS validation must target the same
        # junction (the curation centre), not the project row's legacy guess.
        junction_id = effective_junction_id(project, net)
        counts, _meta, expanded, _approach_edges, _movements = _expanded_demand(
            project, net
        )

        raw_results: list[dict] = []
        skipped: list[dict] = []
        with RunCache(_cache_path()) as cache:
            for index, period_id in enumerate(requested):
                stored = periods_by_id.get(period_id)
                if stored is None or stored.get("status") != "complete":
                    # Not runnable: reported, never simulated with invented demand.
                    skipped.append(
                        {"id": period_id, "message": _no_data_message(period_id, stored)}
                    )
                    continue

                def period_progress(
                    done: int,
                    total: int,
                    step: str,
                    _index: int = index,
                    _period_id: str = period_id,
                ) -> None:
                    fraction = (done / total) if total else 1.0
                    overall = (_index + fraction) / len(requested)
                    progress(round(100 * overall), f"{_period_id} {step}")

                result = optimize_period(
                    net_path,
                    plain_prefix,
                    junction_id,
                    expanded.rows,
                    _period_tuple(period_id),
                    seeded_cfg,
                    cache,
                    demand_format=counts.format,
                    assumptions=expanded.assumptions,
                    fixed_cycle_s=period_cycles.get(period_id, cycle_s),
                    min_hold_s=min_hold_s,
                    progress_cb=period_progress,
                    baseline=baseline,
                )
                raw_results.append(result)
                if result.get("status") != "complete":
                    # no_data (cannot happen: the summary was complete) or a
                    # saturated/over-capacity refusal — visible, never dropped.
                    entry = {
                        "id": period_id,
                        "message": result.get(
                            "message", f"period {period_id} produced no plan"
                        ),
                    }
                    # An over-capacity refusal carries its verdict, so the UI
                    # can show the same explanation card the optimizer wrote.
                    if result.get("recommendation") is not None:
                        entry["recommendation"] = result["recommendation"]
                    skipped.append(entry)

        # PlanOutput list for the complete periods (Task 2.14 does the text).
        plans = plans_payload(raw_results, project_name)["plans"]
        payload = {
            "periods": plans,
            "skipped_periods": skipped,
            "cache_hits": sum(
                int(result.get("cache_hits", 0)) for result in raw_results
            ),
            "wall_time_s": round(time.perf_counter() - started, 1),
            "objective": OBJECTIVE_TEXT,
            "weights": dict(cfg.SCORE_WEIGHTS),
        }
        # Raw per-period dicts (every candidate and seed) for Task 3.8.
        return JobResult(payload, raw=[result_for_json(result) for result in raw_results])

    return run


# --- Endpoints --------------------------------------------------------------


@router.post(
    "/projects/{project_id}/simulate",
    response_model=Job,
    status_code=202,
    tags=["jobs"],
)
def simulate_project(project_id: str, body: SimulateBody):
    """Run the current network once per seed for one period (async job)."""
    project = db.get_project(project_id, _db_path())
    if project is None:
        return _not_found(project_id)
    error = _not_ready(project, project_id)
    if error is not None:
        return error

    summary = _stored_summary(project_id) or {"periods": []}
    periods = {period["id"]: period for period in summary.get("periods", [])}
    period_summary = periods.get(body.period_id)
    if period_summary is None:
        return _invalid(
            f"unknown period id {body.period_id!r}",
            [
                "valid ids are: "
                + ", ".join(period[0] for period in cfg.PERIODS)
            ],
        )
    if period_summary.get("status") != "complete":
        # A single-period request cannot return a plan-less result, so this is
        # refused before any job exists rather than failing inside one.
        return error_response(
            409,
            CODE_PRECONDITION,
            _no_data_message(body.period_id, period_summary),
        )

    try:
        job = job_runner.submit_job(
            "simulate", project_id, _build_simulate_fn(project, period_summary)
        )
    except job_runner.JobConflict as conflict:
        return _job_running(conflict)
    return Job.model_validate(_job_payload(job))


@router.post(
    "/projects/{project_id}/optimize",
    response_model=Job,
    status_code=202,
    tags=["jobs"],
)
def optimize_project(project_id: str, body: OptimizeBody):
    """Optimize the requested (default: complete) periods (async job)."""
    project = db.get_project(project_id, _db_path())
    if project is None:
        return _not_found(project_id)
    error = _not_ready(project, project_id)
    if error is not None:
        return error

    summary = _stored_summary(project_id) or {"periods": []}
    requested, message = _clean_periods(body.periods, summary)
    if message is not None:
        return _invalid(message)
    if not requested:
        return _invalid(
            "no period can be optimized: every configured period is 'no_data'",
            [
                "upload counts for at least one period (AGENTS §7: demand is "
                "never invented)"
            ],
        )

    message = _cycle_checks(body.cycle_s, body.period_cycles)
    if message is not None:
        return _invalid(message)
    period_cycles = dict(body.period_cycles or {})
    if body.min_hold_s is not None:
        message = _hold_checks(
            body.min_hold_s,
            body.cycle_s,
            period_cycles,
            requested,
            _phase_count(project, project_id),
        )
        if message is not None:
            return _invalid(message)
    seeds, message = _seed_checks(body.seeds)
    if message is not None:
        return _invalid(message)
    baseline, message = _baseline_checks(
        body.baseline, lambda: _phase_count(project, project_id)
    )
    if message is not None:
        return _invalid(message)

    try:
        job = job_runner.submit_job(
            "optimize",
            project_id,
            _build_optimize_fn(
                project,
                summary,
                requested,
                seeds,
                body.cycle_s,
                period_cycles,
                body.min_hold_s,
                baseline,
            ),
        )
    except job_runner.JobConflict as conflict:
        return _job_running(conflict)
    return Job.model_validate(_job_payload(job))


@router.get("/jobs/{job_id}", response_model=Job, tags=["jobs"])
def get_job(job_id: str):
    """Poll one job; the result is inlined once it is done (docs/api.md).

    Reading is a plain SQLite row plus, for a finished job, its results file.
    The endpoint is synchronous so Starlette serves it from its worker thread:
    the file read never blocks the event loop.
    """
    job = db.get_job(job_id, _db_path())
    if job is None:
        return error_response(404, CODE_NOT_FOUND, f"no job has the id {job_id!r}")
    return Job.model_validate(_job_payload(job))
