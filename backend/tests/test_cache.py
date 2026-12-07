"""Tests for the SQLite run cache (Task 2.11).

The cache exists so an identical SUMO run is never paid for twice (AGENTS.md
§11). The tests therefore check the two things that can silently go wrong:

* the **key** — it must be a content hash. Same inputs → same key across calls
  and processes (the cache is a file on disk), different seed → different key,
  a changed additional file → different key, and a missing additional file
  (the "before" scenario has no program file) must be a stable, non-crashing
  input rather than an error.
* the **store** — a dict must come back out exactly as it went in, and the
  evaluator from Task 2.10 must skip the runner on the second identical call.

Every test uses a database in pytest's `tmp_path`, never `data/cache.db`. The
integration test at the end is the real proof: `evaluate_plan` is called twice
with a counting fake runner and a real `RunCache`; the runner must be called
once and the second result must be flagged ``cached: True``.
"""

import json
import sqlite3
from pathlib import Path

import pytest

from app import config
from app.optimize.baseline import Scenario
from app.optimize.cache import RunCache, make_key
from app.optimize.evaluate import evaluate_plan

# Canned metrics shaped like `app.sim.metrics.summarize` output, including a
# nested per-approach dict: the cache must not care about the shape, it stores
# whatever dict the runner produced.
METRICS = {
    "avg_delay_s": 20.0,
    "avg_queue_veh": 5.0,
    "throughput_vph": 900.0,
    "max_queue_veh": 9.0,
    "inserted": 152,
    "completed": 150,
    "teleports": 0,
    "collisions": 0,
    "avg_delay_per_approach": {"N": 18.0, "E": 22.0},
}

WEIGHTS = {"w1": 1.0, "w2": 1.0, "w3": 0.05}


class FakeRunner:
    """Injected runner: returns canned metrics and counts every call."""

    def __init__(self, metrics: dict):
        self.metrics = metrics
        self.calls: list[dict] = []

    def __call__(
        self, net_path, routes_path, additional_paths, out_dir, seed, end_s
    ) -> dict:
        self.calls.append({"seed": seed, "end_s": end_s})
        return json.loads(json.dumps(self.metrics))  # fresh, independent dict


@pytest.fixture()
def files(tmp_path: Path) -> dict:
    """A miniature set of run inputs, all real files on disk."""
    net = tmp_path / "net.net.xml"
    routes = tmp_path / "routes.rou.xml"
    program = tmp_path / "program.add.xml"
    empty = tmp_path / "empty.add.xml"
    net.write_text("<net/>", encoding="utf-8")
    routes.write_text("<routes/>", encoding="utf-8")
    program.write_text("<additional><!-- phase 1 --></additional>", encoding="utf-8")
    empty.write_text("", encoding="utf-8")
    return {
        "net": net,
        "routes": routes,
        "program": program,
        "empty": empty,
        "missing": tmp_path / "does-not-exist.add.xml",
    }


def test_make_key_is_stable_for_the_same_inputs(files) -> None:
    first = make_key(files["net"], files["routes"], [files["program"]], 3, 2100)
    second = make_key(files["net"], files["routes"], [files["program"]], 3, 2100)

    assert first == second
    # sha256 hex digest, not a path or a counter.
    assert len(first) == 64
    assert all(character in "0123456789abcdef" for character in first)

    # `str` and `Path` describe the same file, so they must give the same key.
    as_strings = make_key(
        str(files["net"]), str(files["routes"]), [str(files["program"])], 3, 2100
    )
    assert as_strings == first


def test_make_key_changes_with_every_run_input(files) -> None:
    base = make_key(files["net"], files["routes"], [files["program"]], 3, 2100)

    # Different seed, different run (SUMO is stochastic; AGENTS.md §7).
    assert make_key(files["net"], files["routes"], [files["program"]], 7, 2100) != base
    # Different end time, different amount of simulated traffic.
    assert make_key(files["net"], files["routes"], [files["program"]], 3, 3600) != base
    # No program file at all (the "before" scenario) is a different scenario.
    assert make_key(files["net"], files["routes"], [], 3, 2100) != base

    # Content, not filename: rewriting the file under the same name changes the key.
    files["program"].write_text(
        "<additional><!-- phase 2 --></additional>", encoding="utf-8"
    )
    assert make_key(files["net"], files["routes"], [files["program"]], 3, 2100) != base

    # A rewritten network or demand file changes the key too.
    files["net"].write_text("<net version='2'/>", encoding="utf-8")
    assert make_key(files["net"], files["routes"], [files["program"]], 3, 2100) != base


def test_make_key_treats_a_missing_additional_file_as_empty(files) -> None:
    # Task 2.11: "a missing additional file contributes b''". The before
    # scenario passes no additional at all; form a program path that does not
    # exist and assert it hashes exactly like an existing empty file.
    missing = make_key(files["net"], files["routes"], [files["missing"]], 3, 2100)
    empty = make_key(files["net"], files["routes"], [files["empty"]], 3, 2100)
    assert missing == empty

    # Order is fixed: two additionals in the other order are a different run.
    second = files["program"].with_name("second.add.xml")
    second.write_text("<additional/>", encoding="utf-8")
    forward = make_key(files["net"], files["routes"], [files["program"], second], 3, 2100)
    backward = make_key(files["net"], files["routes"], [second, files["program"]], 3, 2100)
    assert forward != backward

    # But a missing NET or ROUTES file is an error, not an empty hash: a key
    # nobody can reproduce is worse than a loud failure.
    with pytest.raises(FileNotFoundError):
        make_key(files["net"], files["missing"], [], 3, 2100)
    with pytest.raises(FileNotFoundError):
        make_key(files["missing"], files["routes"], [], 3, 2100)


def test_put_get_roundtrip_survives_exactly(tmp_path: Path) -> None:
    db = tmp_path / "cache.db"
    with RunCache(db) as cache:
        assert cache.get("no-such-key") is None

        cache.put("key-1", METRICS)
        assert cache.get("key-1") == METRICS

        # get returns a fresh dict: mutating it must not corrupt the store.
        hit = cache.get("key-1")
        hit["avg_delay_s"] = -999.0
        assert cache.get("key-1") == METRICS

        # put replaces an earlier payload for the same key (last result wins).
        cache.put("key-1", {"avg_delay_s": 1.0, "label": "replaced", "n": None})
        assert cache.get("key-1") == {"avg_delay_s": 1.0, "label": "replaced", "n": None}

        # A non-dict payload is a caller bug, not something to store.
        with pytest.raises(TypeError):
            cache.put("key-2", ["not", "a", "dict"])

    assert db.exists()


def test_database_uses_the_task_2_11_schema_and_wal(tmp_path: Path) -> None:
    db = tmp_path / "cache.db"
    with RunCache(db) as cache:
        cache.put("abc", METRICS)

    # Read the file with a plain connection: the on-disk truth, not our object.
    connection = sqlite3.connect(str(db))
    try:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        columns = connection.execute("PRAGMA table_info(runs)").fetchall()
        assert [row[1] for row in columns] == ["key", "payload", "created_at"]
        # key TEXT PRIMARY KEY
        assert [row[1] for row in columns if row[5]] == ["key"]
        stored = connection.execute(
            "SELECT payload, created_at FROM runs WHERE key = 'abc'"
        ).fetchone()
    finally:
        connection.close()

    assert json.loads(stored[0]) == METRICS  # payload TEXT holds JSON
    assert stored[1].endswith("+00:00")  # created_at is an aware UTC timestamp


def test_default_database_is_data_cache_db() -> None:
    # The constructor defaults to config.DATA_DIR / "cache.db"; a test-only
    # database always passes an explicit path instead.
    assert RunCache().db_path == Path(config.DATA_DIR) / "cache.db"


def test_evaluate_plan_hits_the_real_cache(tmp_path: Path, files) -> None:
    """Task 2.11 + 2.10: the real cache makes the second identical run free."""
    runner = FakeRunner(METRICS)
    cache = RunCache(tmp_path / "cache.db")
    scenario = Scenario(net_path=files["net"], additional_paths=[], label="before")
    arguments = dict(
        routes_path=files["routes"],
        seed=3,
        warmup_s=config.WARMUP_S,
        eval_s=config.EVAL_S,
        end_s=config.WARMUP_S + config.EVAL_S,
        net_path=files["net"],
        junction_id="1",
        weights=WEIGHTS,
        cache=cache,
    )

    try:
        first = evaluate_plan(runner, scenario, **arguments)
        assert first["cached"] is False
        assert first["metrics"] == METRICS
        assert first["score"] == 20.0 + 5.0 - 0.05 * 900.0  # -20.0
        assert len(runner.calls) == 1

        # Same inputs, fresh cache object on the same file: the key must match
        # because it is derived from file content, seed and end time only.
        reopened = RunCache(tmp_path / "cache.db")
        try:
            second = evaluate_plan(runner, scenario, **{**arguments, "cache": reopened})
        finally:
            reopened.close()

        assert second["cached"] is True
        assert second["metrics"] == first["metrics"]
        assert second["score"] == first["score"]  # recomputed, not cached
        assert len(runner.calls) == 1  # the runner was NOT asked again
    finally:
        cache.close()
