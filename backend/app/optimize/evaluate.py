"""Score a scenario with the AGENTS.md §9 objective, across several seeds.

One candidate is only trustworthy once it has been simulated on more than one
seed: SUMO's vehicle insertion and driver parameters are stochastic, so a plan
that wins on one seed may lose on the next. This module is the thin layer that
turns "run this scenario" into "a score with a variance":

* `compute_score` is the objective itself, a pure function of a metrics dict and
  the (human-confirmable) weights:
  ``w1 * avg_delay_s + w2 * avg_queue_veh - w3 * throughput_vph``.
* `evaluate_plan` performs one run (through an injected runner), scores it, and
  uses the optional duck-typed `cache` to avoid repeating an identical run
  (AGENTS.md §11).
* `evaluate_across_seeds` repeats that per seed and reports the mean and the
  SAMPLE standard deviation (``ddof=1``), so "±" in a plan is the spread of the
  seeds actually simulated, not an assumption.

The objective weights are stored **inside every result dict** (AGENTS.md §9:
"Store the chosen objective with every result"). A cached payload is the
metrics dict only: scores are recomputed on every call, so changing the weights
never silently reuses a score computed with old weights.

The `runner` is injected so tests need no SUMO. Its contract is::

    runner(net_path, routes_path, additional_paths, out_dir, seed, end_s)
        -> metrics dict   # same shape as app.sim.metrics.summarize

`sim_runner` is the real default: it runs `SimRunner` (Task 1.7) and summarizes
the outputs (Task 1.8). It needs `warmup_s`, `eval_s` and `junction_id`, which
the runner contract does not carry, so `evaluate_plan` binds them with
`functools.partial` when it is handed `None`.

Besides the scalar metrics, `sim_runner` reports ``sim_pairs`` —
``{(approach, turn): completed_count}`` for the evaluation window — because the
GEH check (Task 2.12) needs simulated counts at the same movement granularity as
full-format demand. `evaluate_across_seeds` averages those pairs across seeds
into ``sim_pairs_mean``; a runner that reports no pairs (the fake runners in the
tests) simply produces no ``sim_pairs_mean`` key rather than a fabricated one.

The cache stores JSON, and JSON has no tuple keys. The payload therefore encodes
``sim_pairs`` as a list of ``[approach, turn, count]`` triples and decodes it on
a hit, so a cached run can never come back with stringified movement keys (which
would silently make turn-level GEH compare the wrong things). Every other field
round-trips unchanged.

The cache interface (implemented by Task 2.11, duck-typed here on purpose so
this module does not depend on that task):

* ``cache.key(net_path, routes_path, additional_paths, seed, end_s) -> str``
* ``cache.get(key) -> dict | None`` (the payload `put` received)
* ``cache.put(key, payload)``

``cache=None`` means no caching.
"""

import math
from functools import partial
from pathlib import Path

from app import config
from app.sim.metrics import parse_vehroute, summarize
from app.sim.network import (
    junction_approaches_tolerant,
    junction_movements,
    load_net,
)
from app.sim.run import SimRunner

# Sub-folder of config.TMP_DIR that holds evaluation runs.
_EVAL_RUN_DIRNAME = "eval"

# Metrics key holding the simulated ``(approach, turn) -> completed`` counts.
_SIM_PAIRS = "sim_pairs"

# Objective terms, in the form the weights and metrics dicts use. Missing keys
# are a caller bug, so `compute_score` names them instead of raising KeyError.
_OBJECTIVE_TERMS = (
    ("w1", "avg_delay_s"),
    ("w2", "avg_queue_veh"),
    ("w3", "throughput_vph"),
)


def compute_score(metrics: dict, weights: dict) -> float:
    """Return the AGENTS.md §9 objective for one run; lower is better.

    The weights are named ``w1``/``w2``/``w3`` in `config.SCORE_WEIGHTS`; the
    throughput term is subtracted because the objective is to be *minimized*
    and higher throughput is better.

    Pure: no I/O, no globals beyond the documented names. Raises `ValueError`
    naming every missing weight or metric, so a typo cannot quietly produce a
    score that ignores a term.
    """
    missing = [name for name, _metric in _OBJECTIVE_TERMS if name not in weights]
    missing += [
        f"metrics[{metric!r}]"
        for _name, metric in _OBJECTIVE_TERMS
        if metric not in metrics
    ]
    if missing:
        raise ValueError(
            "cannot compute the objective; missing " + ", ".join(sorted(missing))
        )
    return float(
        weights["w1"] * metrics["avg_delay_s"]
        + weights["w2"] * metrics["avg_queue_veh"]
        - weights["w3"] * metrics["throughput_vph"]
    )


def sim_runner(
    net_path,
    routes_path,
    additional_paths,
    out_dir,
    seed: int,
    end_s: int,
    *,
    warmup_s: float = config.WARMUP_S,
    eval_s: float = config.EVAL_S,
    junction_id: str | None = None,
    kept_edges: set[str] | None = None,
    approach_names: dict[str, str] | None = None,
) -> dict:
    """The real runner: SUMO run (Task 1.7) + metrics (Task 1.8).

    Keyword-only arguments are what the injected runner contract does not carry;
    `evaluate_plan` supplies them when it is given ``runner=None``. `end_s` must
    cover ``warmup_s + eval_s`` (Task 2.4 builds flows that long), otherwise
    `summarize` refuses, which is the honest failure.

    `kept_edges` is the curated intersection's edge set (Task C.3): per-approach
    metrics and movement counts then cover only those edges, so an excluded arm
    is never reported as a zero. ``None`` keeps the whole-junction behaviour.
    `approach_names` (``curation.arm_token_map``) keys both the metrics and the
    simulated movement counts by the curated arm token; ``None`` keeps the
    compass-label/edge-id behaviour.
    """
    if junction_id is None:
        raise ValueError(
            "sim_runner needs a junction_id to attribute metrics per approach"
        )
    output = SimRunner().run(
        Path(net_path),
        Path(routes_path),
        list(additional_paths),
        Path(out_dir),
        seed,
        0,  # begin: flows start at 0; warm-up is excluded in the metrics window
        end_s,
    )
    metrics = summarize(
        net_path,
        junction_id,
        output.paths,
        warmup_s,
        eval_s,
        end_s,
        kept_edges=kept_edges,
        approach_names=approach_names,
    )
    metrics[_SIM_PAIRS] = _movement_counts(
        output.paths["vehroute"],
        warmup_s,
        net_path,
        junction_id,
        kept_edges=kept_edges,
        approach_names=approach_names,
    )
    return metrics


def _movement_counts(
    vehroute_path,
    warmup_s: float,
    net_path,
    junction_id: str,
    kept_edges: set[str] | None = None,
    approach_names: dict[str, str] | None = None,
) -> dict:
    """Completed vehicles per ``(approach label, turn)`` in the evaluation window.

    `parse_vehroute` counts ``(first_edge, last_edge)`` pairs — the two edges of
    every embedded flow route (Task 1.6). `junction_movements` supplies the turn
    of each such movement, and the approach name comes from
    `junction_approaches_tolerant` (a diagonal arm is keyed by its edge id, so a
    curated arm that a human named is still attributed; Task C.2). A pair the
    junction does not offer is skipped: it cannot be a movement of this
    intersection. With `kept_edges`, a movement touching an excluded edge is
    skipped too (Task C.3). `approach_names` replaces the label with the curated
    arm token, so the pair keys match the uploaded demand rows and would be the
    same keys the observed side of GEH uses.
    """
    net = load_net(net_path)
    approaches, _warnings = junction_approaches_tolerant(
        net, junction_id, fallback_to_edge_id=True
    )
    names = approach_names or {}
    label_by_edge = {
        approach.edge_id: (
            names.get(approach.edge_id)
            or approach.label
            or approach.edge_id
        )
        for approach in approaches
    }
    by_edges = {
        (movement.from_edge_id, movement.to_edge_id): (
            label_by_edge.get(movement.from_edge_id, movement.from_edge_id),
            movement.turn,
        )
        for movement in junction_movements(net, junction_id)
        if kept_edges is None
        or (movement.from_edge_id in kept_edges and movement.to_edge_id in kept_edges)
    }
    counts: dict[tuple[str, str], int] = {}
    for (first_edge, last_edge), count in parse_vehroute(
        vehroute_path, warmup_s
    ).items():
        movement = by_edges.get((first_edge, last_edge))
        if movement is None:
            continue
        counts[movement] = counts.get(movement, 0) + count
    return counts


def _run_dir(scenario, seed: int) -> Path:
    """Where this run's SUMO outputs go.

    Deterministic per (scenario label, seed) and inside `config.TMP_DIR`, so a
    run never writes into the repo's tracked files. SUMO overwrites its four
    outputs, so repeating the same (label, seed) is safe; callers that run two
    identical evaluations concurrently must give them separate directories.
    """
    return Path(config.TMP_DIR) / _EVAL_RUN_DIRNAME / f"{scenario.label}_seed{seed}"


def evaluate_plan(
    runner,
    scenario,
    routes_path,
    seed: int,
    warmup_s: float,
    eval_s: float,
    end_s: int,
    net_path,
    junction_id: str,
    weights: dict,
    cache=None,
    kept_edges: set[str] | None = None,
    approach_names: dict[str, str] | None = None,
) -> dict:
    """Simulate `scenario` once on `seed` and score it.

    Returns ``{"label", "seed", "score", "metrics", "weights", "cached"}``.
    ``weights`` is embedded in the result (AGENTS.md §9), including on a cache
    hit, where only the metrics are reused and the score is recomputed.

    `net_path` is the network the cache key is built from and `junction_id` is
    what per-approach attribution needs; `scenario.net_path` is what actually
    runs (a candidate scenario may run a rebuilt enforcer variant).
    `kept_edges` scopes the real runner's metrics to the curated arms (Task C.3).
    `approach_names` keys those metrics by the curated arm token (``None`` keeps
    compass labels / edge ids).

    `runner=None` uses `sim_runner` with this call's `warmup_s`, `eval_s`,
    `junction_id`, `kept_edges` and `approach_names`. The cache key covers the
    files, seed and end time only — as the Task 2.11 interface specifies — so
    all evaluations of one project must share the same warm-up/evaluation window
    (the `config` defaults).
    """
    if runner is None:
        runner = partial(
            sim_runner,
            warmup_s=warmup_s,
            eval_s=eval_s,
            junction_id=junction_id,
            kept_edges=kept_edges,
            approach_names=approach_names,
        )

    key = None
    if cache is not None:
        key = cache.key(
            net_path, routes_path, list(scenario.additional_paths), seed, end_s
        )
        cached_metrics = cache.get(key)
        if cached_metrics is not None:
            cached_metrics = _decode_payload(cached_metrics)
            return {
                "label": scenario.label,
                "seed": seed,
                "score": compute_score(cached_metrics, weights),
                "metrics": cached_metrics,
                "weights": dict(weights),
                "cached": True,
            }

    metrics = runner(
        scenario.net_path,
        routes_path,
        list(scenario.additional_paths),
        _run_dir(scenario, seed),
        seed,
        end_s,
    )

    if cache is not None:
        # Only the expensive part (SUMO metrics) is cached; the score follows
        # from the weights in force now.
        cache.put(key, _encode_payload(metrics))

    return {
        "label": scenario.label,
        "seed": seed,
        "score": compute_score(metrics, weights),
        "metrics": metrics,
        "weights": dict(weights),
        "cached": False,
    }


def _encode_payload(metrics: dict) -> dict:
    """JSON-safe copy of `metrics` for the cache (tuple keys are not JSON).

    ``sim_pairs`` is the only tuple-keyed field. It becomes a list of
    ``[approach, turn, count]`` triples, sorted so equal metrics always encode
    to the same bytes; everything else is passed through untouched.
    """
    payload = dict(metrics)
    pairs = payload.get(_SIM_PAIRS)
    if pairs is not None:
        payload[_SIM_PAIRS] = [
            [approach, turn, count]
            for (approach, turn), count in sorted(pairs.items())
        ]
    return payload


def _decode_payload(payload: dict) -> dict:
    """Undo `_encode_payload` after a cache hit, restoring tuple movement keys."""
    metrics = dict(payload)
    pairs = metrics.get(_SIM_PAIRS)
    if isinstance(pairs, list):
        metrics[_SIM_PAIRS] = {
            (approach, turn): count for approach, turn, count in pairs
        }
    return metrics


def _sample_std(values: list[float]) -> float:
    """Sample standard deviation with ``ddof=1`` (the variance of the seeds run).

    One value has no sample variance; 0.0 is returned and the caller is
    expected to run ``config.SEEDS`` (three), which is what Task 2.13 does. The
    number is computed with `math.fsum` so the small sums here are exact to
    floating point.
    """
    if len(values) < 2:
        return 0.0
    mean = math.fsum(values) / len(values)
    variance = math.fsum((value - mean) ** 2 for value in values) / (
        len(values) - 1
    )
    return math.sqrt(variance)


def _metrics_mean(per_seed_metrics: list[dict]) -> dict:
    """Mean of every numeric scalar metric present in all seeds.

    Convenience for the optimizer's before/after report (Task 2.13), which
    prints average delay, queue and throughput with the score ± std. Nested
    dicts (per-approach breakdowns) are the job of `_nested_mean`: their keys
    can differ per seed, so they need the "average only what a seed reported"
    rule rather than plain key intersection.
    """
    if not per_seed_metrics:
        return {}
    shared = set(per_seed_metrics[0])
    for metrics in per_seed_metrics[1:]:
        shared &= set(metrics)
    means = {}
    for name in sorted(shared):
        values = [metrics[name] for metrics in per_seed_metrics]
        if all(
            isinstance(value, (int, float)) and not isinstance(value, bool)
            for value in values
        ):
            means[name] = math.fsum(values) / len(values)
    return means


def _nested_mean(per_seed_metrics: list[dict], name: str) -> dict[str, float]:
    """Mean of one per-approach dict across the seeds that actually carry it.

    Only seeds that report an approach contribute to its mean: a seed that does
    not report it neither drags the value to zero nor hides the gap. An approach
    absent from every seed is omitted, the same rule Task 1.8 applies to the
    per-approach dicts themselves. The containing key is always present (empty
    when no seed reported the breakdown), because docs/api.md `Metrics`
    requires it.
    """
    values: dict[str, list[float]] = {}
    for metrics in per_seed_metrics:
        for approach, value in (metrics.get(name) or {}).items():
            values.setdefault(approach, []).append(float(value))
    return {
        approach: math.fsum(entries) / len(entries)
        for approach, entries in sorted(values.items())
    }


def _contract_metrics(
    per_seed_metrics: list[dict],
    seeds: list[int],
    score_mean: float,
    weights: dict,
    warmup_s: float,
    eval_s: float,
) -> dict:
    """The full 15-field `Metrics` body (docs/api.md) from the per-seed runs.

    `_metrics_mean` contributes the scalar means; this adds the per-approach
    means, the run constants (``warmup_s``, ``eval_s``), the seed list, the mean
    ``score`` and the ``weights`` the score was computed with. The result is
    what a plan's ``before``/``after`` carries, so it satisfies the same
    contract as the `POST /simulate` metrics instead of a shorter summary.
    """
    metrics = _metrics_mean(per_seed_metrics)
    metrics["avg_delay_per_approach"] = _nested_mean(
        per_seed_metrics, "avg_delay_per_approach"
    )
    metrics["queue_per_approach"] = _nested_mean(
        per_seed_metrics, "queue_per_approach"
    )
    # docs/api.md types these as int seconds; config windows are whole seconds.
    metrics["warmup_s"] = int(warmup_s)
    metrics["eval_s"] = int(eval_s)
    metrics["seeds"] = list(seeds)
    metrics["score"] = score_mean
    metrics["weights"] = dict(weights)
    return metrics


def _sim_pairs_mean(per_seed_metrics: list[dict]) -> dict | None:
    """Mean simulated count per ``(approach, turn)`` across the seeds, or None.

    ``None`` means no seed reported ``sim_pairs`` (a runner that cannot produce
    per-movement counts), which the optimizer must report as ``no_data`` rather
    than invent a validation result. A movement present on one seed but not
    another is averaged with 0 for the seeds that did not report it: no seed's
    silence may be read as "this movement did not exist".
    """
    pairs = [metrics.get(_SIM_PAIRS) for metrics in per_seed_metrics]
    if not pairs or any(entry is None for entry in pairs):
        return None
    keys = sorted(set().union(*(set(entry) for entry in pairs)))
    return {
        key: math.fsum(entry.get(key, 0.0) for entry in pairs) / len(pairs)
        for key in keys
    }


def evaluate_across_seeds(
    runner,
    scenario,
    routes_path,
    seeds,
    warmup_s: float,
    eval_s: float,
    end_s: int,
    net_path,
    junction_id: str,
    weights: dict,
    cache=None,
    kept_edges: set[str] | None = None,
    approach_names: dict[str, str] | None = None,
) -> dict:
    """Evaluate one scenario on every seed in `seeds`; report score mean ± std.

    Returns ``{"label", "seeds", "runs", "scores", "metrics_mean",
    "score_mean", "score_std", "weights", "cache_hits"}``:

    * ``runs`` — the per-seed `evaluate_plan` result dicts (metrics + score);
    * ``scores`` — per-seed scores, in `seeds` order;
    * ``metrics_mean`` — the full docs/api.md `Metrics` body: scalar means plus
      the per-approach means, ``warmup_s``, ``eval_s``, ``seeds``, ``score``
      (= ``score_mean``) and ``weights`` (`_contract_metrics`);
    * ``score_mean`` / ``score_std`` — mean and SAMPLE standard deviation
      (``ddof=1``) of those scores, the "report the mean and variance" rule in
      AGENTS.md §7; lower is better;
    * ``weights`` — the objective in force, stored with the result
      (AGENTS.md §9).

    `seeds` must be non-empty: a score with no run behind it would be fabrication.
    """
    seeds = list(seeds)
    if not seeds:
        raise ValueError("evaluate_across_seeds needs at least one seed")

    runs = [
        evaluate_plan(
            runner,
            scenario,
            routes_path,
            seed,
            warmup_s,
            eval_s,
            end_s,
            net_path,
            junction_id,
            weights,
            cache=cache,
            kept_edges=kept_edges,
            approach_names=approach_names,
        )
        for seed in seeds
    ]
    scores = [run["score"] for run in runs]
    score_mean = math.fsum(scores) / len(scores)

    result = {
        "label": scenario.label,
        "seeds": seeds,
        "runs": runs,
        "scores": scores,
        "metrics_mean": _contract_metrics(
            [run["metrics"] for run in runs],
            seeds,
            score_mean,
            weights,
            warmup_s,
            eval_s,
        ),
        "score_mean": score_mean,
        "score_std": _sample_std(scores),
        "weights": dict(weights),
        "cache_hits": sum(1 for run in runs if run["cached"]),
    }
    # Only present when the runner actually reported per-movement counts: an
    # absent key is what tells the optimizer "GEH: no data, do not invent it".
    sim_pairs_mean = _sim_pairs_mean([run["metrics"] for run in runs])
    if sim_pairs_mean is not None:
        result["sim_pairs_mean"] = sim_pairs_mean
    return result
