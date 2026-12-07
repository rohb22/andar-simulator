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
from app.sim.metrics import summarize
from app.sim.run import SimRunner

# Sub-folder of config.TMP_DIR that holds evaluation runs.
_EVAL_RUN_DIRNAME = "eval"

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
) -> dict:
    """The real runner: SUMO run (Task 1.7) + metrics (Task 1.8).

    Keyword-only arguments are what the injected runner contract does not carry;
    `evaluate_plan` supplies them when it is given ``runner=None``. `end_s` must
    cover ``warmup_s + eval_s`` (Task 2.4 builds flows that long), otherwise
    `summarize` refuses, which is the honest failure.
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
    return summarize(
        net_path, junction_id, output.paths, warmup_s, eval_s, end_s
    )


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
) -> dict:
    """Simulate `scenario` once on `seed` and score it.

    Returns ``{"label", "seed", "score", "metrics", "weights", "cached"}``.
    ``weights`` is embedded in the result (AGENTS.md §9), including on a cache
    hit, where only the metrics are reused and the score is recomputed.

    `net_path` is the network the cache key is built from and `junction_id` is
    what per-approach attribution needs; `scenario.net_path` is what actually
    runs (a candidate scenario may run a rebuilt enforcer variant).

    `runner=None` uses `sim_runner` with this call's `warmup_s`, `eval_s` and
    `junction_id`. The cache key covers the files, seed and end time only — as
    the Task 2.11 interface specifies — so all evaluations of one project must
    share the same warm-up/evaluation window (the `config` defaults).
    """
    if runner is None:
        runner = partial(
            sim_runner,
            warmup_s=warmup_s,
            eval_s=eval_s,
            junction_id=junction_id,
        )

    key = None
    if cache is not None:
        key = cache.key(
            net_path, routes_path, list(scenario.additional_paths), seed, end_s
        )
        cached_metrics = cache.get(key)
        if cached_metrics is not None:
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
        cache.put(key, metrics)

    return {
        "label": scenario.label,
        "seed": seed,
        "score": compute_score(metrics, weights),
        "metrics": metrics,
        "weights": dict(weights),
        "cached": False,
    }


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
    dicts (per-approach breakdowns) are not averaged: their keys can differ per
    seed, and averaging them would hide a missing approach.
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
) -> dict:
    """Evaluate one scenario on every seed in `seeds`; report score mean ± std.

    Returns ``{"label", "seeds", "runs", "scores", "metrics_mean",
    "score_mean", "score_std", "weights", "cache_hits"}``:

    * ``runs`` — the per-seed `evaluate_plan` result dicts (metrics + score);
    * ``scores`` — per-seed scores, in `seeds` order;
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
        )
        for seed in seeds
    ]
    scores = [run["score"] for run in runs]

    return {
        "label": scenario.label,
        "seeds": seeds,
        "runs": runs,
        "scores": scores,
        "metrics_mean": _metrics_mean([run["metrics"] for run in runs]),
        "score_mean": math.fsum(scores) / len(scores),
        "score_std": _sample_std(scores),
        "weights": dict(weights),
        "cache_hits": sum(1 for run in runs if run["cached"]),
    }
