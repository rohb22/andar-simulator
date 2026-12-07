"""Tests for the objective score and the seed-variance evaluator (Task 2.10).

No SUMO here: the runner is injected, so every test is arithmetic on canned
metrics. The numbers are the ones in docs/tasks/phase-2.md Task 2.10:

    weights: w1 = 1.0, w2 = 1.0, w3 = 0.05
    seed 3: avg_delay 20 s, avg_queue 5 veh, throughput 900 vph
        score = 1*20 + 1*5 - 0.05*900 = 20 + 5 - 45 = -20
    seed 7: avg_delay 40 s, avg_queue 10 veh, throughput 800 vph
        score = 1*40 + 1*10 - 0.05*800 = 40 + 10 - 40 = 10

    mean = (-20 + 10) / 2 = -5
    sample std (ddof=1) = sqrt(((-20 - -5)^2 + (10 - -5)^2) / (2 - 1))
                        = sqrt((225 + 225) / 1) = sqrt(450) = 21.2132

The cache is a counting stub with the duck-typed interface from Task 2.10:
``key(...)``, ``get(key)``, ``put(key, payload)``. It counts calls so the
cache-hit test can prove the runner was never asked to run again.
"""

import math
from pathlib import Path

from app import config
from app.optimize.baseline import Scenario
from app.optimize.evaluate import compute_score, evaluate_across_seeds, evaluate_plan

# The GUESS objective (config.SCORE_WEIGHTS) written out so the arithmetic in
# the module docstring is self-contained.
WEIGHTS = {"w1": 1.0, "w2": 1.0, "w3": 0.05}

METRICS_BY_SEED = {
    3: {
        "avg_delay_s": 20.0,
        "avg_queue_veh": 5.0,
        "throughput_vph": 900.0,
        "max_queue_veh": 9.0,
        "inserted": 152,
        "completed": 150,
        "teleports": 0,
        "collisions": 0,
        # Nested per-approach data is averaged per key by `_nested_mean`, only
        # over the seeds that report the key.
        "avg_delay_per_approach": {"N": 18.0, "E": 22.0},
        "queue_per_approach": {"N": 4.0, "E": 6.0},
    },
    7: {
        "avg_delay_s": 40.0,
        "avg_queue_veh": 10.0,
        "throughput_vph": 800.0,
        "max_queue_veh": 15.0,
        "inserted": 140,
        "completed": 133,
        "teleports": 0,
        "collisions": 0,
        "avg_delay_per_approach": {"N": 36.0, "E": 44.0},
        # "W" exists on this seed only: its mean is this seed's own value, not
        # a value diluted by a seed that never reported the approach.
        "queue_per_approach": {"N": 8.0, "E": 12.0, "W": 30.0},
    },
}

# The full Metrics contract (docs/api.md), field for field. The plan's
# `before`/`after` must carry exactly these keys.
METRICS_KEYS = {
    "avg_delay_s",
    "avg_delay_per_approach",
    "avg_queue_veh",
    "max_queue_veh",
    "queue_per_approach",
    "throughput_vph",
    "inserted",
    "completed",
    "teleports",
    "collisions",
    "warmup_s",
    "eval_s",
    "seeds",
    "score",
    "weights",
}


class FakeRunner:
    """Injected runner: returns canned metrics and records every call."""

    def __init__(self, metrics_by_seed: dict[int, dict]):
        self.metrics_by_seed = metrics_by_seed
        self.calls: list[dict] = []

    def __call__(
        self, net_path, routes_path, additional_paths, out_dir, seed, end_s
    ) -> dict:
        self.calls.append(
            {
                "net_path": Path(net_path),
                "routes_path": Path(routes_path),
                "additional_paths": [Path(path) for path in additional_paths],
                "out_dir": Path(out_dir),
                "seed": seed,
                "end_s": end_s,
            }
        )
        # A fresh dict per call: a caller mutating one result must not corrupt
        # the next seed's canned metrics.
        return dict(self.metrics_by_seed[seed])


class CountingCache:
    """Duck-typed run cache that counts every interface call."""

    def __init__(self):
        self.store: dict[str, dict] = {}
        self.key_calls = 0
        self.get_calls = 0
        self.put_calls = 0

    def key(self, net_path, routes_path, additional_paths, seed, end_s) -> str:
        self.key_calls += 1
        return "|".join(
            [
                str(net_path),
                str(routes_path),
                ",".join(str(path) for path in additional_paths),
                str(seed),
                str(end_s),
            ]
        )

    def get(self, key: str) -> dict | None:
        self.get_calls += 1
        return self.store.get(key)

    def put(self, key: str, payload: dict) -> None:
        self.put_calls += 1
        self.store[key] = payload


def _scenario() -> Scenario:
    """A before-scenario shape; the fake runner never opens the files."""
    return Scenario(
        net_path=Path("scratch") / "net.net.xml",
        additional_paths=[],
        label="before",
    )


def test_compute_score_is_the_weighted_objective() -> None:
    # Pure function, both canned rows, plus the config default (same values).
    assert compute_score(METRICS_BY_SEED[3], WEIGHTS) == -20.0
    assert compute_score(METRICS_BY_SEED[7], WEIGHTS) == 10.0
    assert compute_score(METRICS_BY_SEED[3], config.SCORE_WEIGHTS) == -20.0

    # Throughput is SUBTRACTED: more throughput lowers the score.
    better = {"avg_delay_s": 20.0, "avg_queue_veh": 5.0, "throughput_vph": 1000.0}
    assert compute_score(better, WEIGHTS) == 20.0 + 5.0 - 50.0

    # A misspelled weight/metric fails loudly instead of dropping a term.
    try:
        compute_score({"avg_delay_s": 1.0}, WEIGHTS)
    except ValueError as error:
        assert "avg_queue_veh" in str(error)
        assert "throughput_vph" in str(error)
    else:  # pragma: no cover - the raise above is the asserted behaviour
        raise AssertionError("compute_score accepted a metrics dict with no queue")


def test_evaluate_across_seeds_reports_mean_and_sample_std() -> None:
    runner = FakeRunner(METRICS_BY_SEED)
    scenario = _scenario()

    result = evaluate_across_seeds(
        runner,
        scenario,
        Path("scratch") / "routes.xml",
        [3, 7],
        warmup_s=config.WARMUP_S,
        eval_s=config.EVAL_S,
        end_s=config.WARMUP_S + config.EVAL_S,
        net_path=scenario.net_path,
        junction_id="1",
        weights=WEIGHTS,
    )

    # One run per seed, in order, with the score arithmetic above.
    assert len(runner.calls) == 2
    assert [call["seed"] for call in runner.calls] == [3, 7]
    assert [call["end_s"] for call in runner.calls] == [2100, 2100]
    assert result["seeds"] == [3, 7]
    assert result["scores"] == [-20.0, 10.0]
    assert [run["score"] for run in result["runs"]] == [-20.0, 10.0]

    # mean = (-20 + 10) / 2 = -5; sample std = sqrt(450) = 21.2132…
    assert result["score_mean"] == -5.0
    assert round(result["score_std"], 2) == 21.21
    assert math.isclose(result["score_std"], math.sqrt(450), rel_tol=0, abs_tol=1e-12)
    assert result["cache_hits"] == 0
    assert [run["cached"] for run in result["runs"]] == [False, False]

    # The objective is stored with the result AND with every seed's run.
    assert result["weights"] == WEIGHTS
    assert all(run["weights"] == WEIGHTS for run in result["runs"])

    # Numeric scalars are averaged for the before/after report (Task 2.13).
    assert result["metrics_mean"]["avg_delay_s"] == 30.0
    assert result["metrics_mean"]["avg_queue_veh"] == 7.5
    assert result["metrics_mean"]["throughput_vph"] == 850.0

    # The per-approach dicts are averaged key-wise, over the seeds that report
    # the key: "W" only exists on seed 7, so it keeps that seed's own mean.
    assert result["metrics_mean"]["avg_delay_per_approach"] == {
        "N": 27.0,
        "E": 33.0,
    }
    assert result["metrics_mean"]["queue_per_approach"] == {
        "E": 9.0,
        "N": 6.0,
        "W": 30.0,
    }

    # ... and the mean dict is the FULL 15-field Metrics contract, so a plan's
    # before/after can carry it unchanged (docs/api.md `Metrics`).
    assert set(result["metrics_mean"]) == METRICS_KEYS
    assert result["metrics_mean"]["warmup_s"] == config.WARMUP_S
    assert result["metrics_mean"]["eval_s"] == config.EVAL_S
    assert result["metrics_mean"]["seeds"] == [3, 7]
    assert result["metrics_mean"]["score"] == result["score_mean"] == -5.0
    assert result["metrics_mean"]["weights"] == WEIGHTS


def test_cache_hit_skips_the_runner_and_keeps_weights() -> None:
    runner = FakeRunner(METRICS_BY_SEED)
    cache = CountingCache()
    scenario = _scenario()
    arguments = dict(
        routes_path=Path("scratch") / "routes.xml",
        seed=3,
        warmup_s=config.WARMUP_S,
        eval_s=config.EVAL_S,
        end_s=config.WARMUP_S + config.EVAL_S,
        net_path=scenario.net_path,
        junction_id="1",
        weights=WEIGHTS,
        cache=cache,
    )

    first = evaluate_plan(runner, scenario, **arguments)
    assert first["cached"] is False
    assert first["score"] == -20.0
    assert first["weights"] == WEIGHTS
    # 1 runner call, 1 miss, 1 store.
    assert len(runner.calls) == 1
    assert (cache.key_calls, cache.get_calls, cache.put_calls) == (1, 1, 1)

    second = evaluate_plan(runner, scenario, **arguments)
    # The cache answers, the runner is NOT called a second time, and the score
    # is recomputed from the cached metrics with the weights in force.
    assert second["cached"] is True
    assert second["score"] == -20.0
    assert second["weights"] == WEIGHTS
    assert second["metrics"] == first["metrics"]
    assert len(runner.calls) == 1
    assert (cache.key_calls, cache.get_calls, cache.put_calls) == (2, 2, 1)
