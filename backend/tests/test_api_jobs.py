"""Task 3.7: the job runner, `POST /simulate`, `POST /optimize`, `GET /jobs/{id}`.

Every test builds a real fixture project (multipart `crossing.osm.xml`,
`ANDAR_DATA_DIR` -> pytest's `tmp_path`) and uploads `counts_full.csv`, exactly
like `test_api_demand.py`, so the endpoints run their real preconditions. The
jobs themselves are stubbed:

* the two job builders (`_build_simulate_fn` / `_build_optimize_fn`) are
  replaced with functions returning a canned payload, which is what exercises
  the runner (queued -> running -> done/failed, result file, 409 guards); and
* for the "skip the periods with no data" test the *optimizer* is replaced
  (`jobs_api.optimize_period`), so the real endpoint + real job body run and
  build `skipped_periods` from the stored summary — no SUMO, no invented demand.

The end-to-end run against real SUMO is the recorded live transcript
(`docs/evidence/phase3-transcript.txt`), not a unit test.
"""

import json
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.api import jobs as jobs_api
from app.api import projects as projects_api
from app.jobs import runner as job_runner
from app.main import app
from app.sim.network import load_net
from app.sim.run import SimRunError

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"
FIXTURE_OSM = FIXTURE_DIR / "crossing.osm.xml"
COUNTS_FULL = FIXTURE_DIR / "counts_full.csv"
T_JUNCTION_OSM = FIXTURE_DIR / "t_junction.osm.xml"
SIMPLE_INTERSECTION = FIXTURE_DIR / "demand_simple.csv"

client = TestClient(app)

# How long a stubbed job may take before the test fails (threads, real files).
WAIT_S = 20.0


# --- Fixtures ---------------------------------------------------------------


@pytest.fixture()
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Scratch data root: app.db, cache.db and project folders live here."""
    monkeypatch.setenv(projects_api.DATA_DIR_ENV, str(tmp_path))
    return tmp_path


@pytest.fixture()
def project(data_dir: Path) -> dict:
    """A freshly built fixture project (network_ready, junction ``"1"``)."""
    with FIXTURE_OSM.open("rb") as handle:
        response = client.post(
            "/projects",
            data={"name": "Fixture crossing"},
            files={"osm_file": ("crossing.osm.xml", handle, "application/xml")},
        )
    assert response.status_code == 201, response.text
    return response.json()["project"]


def _upload(project_id: str, content: str, filename: str = "counts.csv"):
    """POST one counts CSV as multipart (the Task 3.6 endpoint)."""
    return client.post(
        f"/projects/{project_id}/demand",
        files={"csv_file": (filename, content.encode("utf-8"), "text/csv")},
    )


@pytest.fixture()
def ready_project(project: dict) -> dict:
    """The fixture project with `counts_full.csv` uploaded (demand_ready)."""
    response = _upload(project["id"], COUNTS_FULL.read_text(encoding="utf-8"))
    assert response.status_code == 200, response.text
    assert response.json()["demand"]["valid"] is True
    return project


def _am_only_csv() -> str:
    """`counts_full.csv` cut down to its two AM-peak bins (other periods empty)."""
    lines = COUNTS_FULL.read_text(encoding="utf-8").splitlines()
    rows = [line for line in lines[1:] if line.split(",")[3] in ("07:00", "08:00")]
    return "\n".join([lines[0], *rows]) + "\n"


def _wait(job_id: str, timeout: float = WAIT_S) -> dict:
    """Poll `GET /jobs/{id}` until the job is done or failed."""
    deadline = time.monotonic() + timeout
    body: dict = {}
    while time.monotonic() < deadline:
        response = client.get(f"/jobs/{job_id}")
        assert response.status_code == 200, response.text
        body = response.json()
        if body["status"] in ("done", "failed"):
            return body
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not finish within {timeout}s: {body}")


def _wait_for_status(job_id: str, status: str, timeout: float = WAIT_S) -> dict:
    """Poll until the job reaches one non-terminal status (e.g. ``running``)."""
    deadline = time.monotonic() + timeout
    body: dict = {}
    while time.monotonic() < deadline:
        body = client.get(f"/jobs/{job_id}").json()
        if body["status"] == status:
            return body
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} never became {status!r}: {body}")


def _stub_builder(payload: dict, gate: threading.Event | None = None,
                  progress: tuple[int, str] | None = None):
    """Replace a job builder with one returning `payload` (optionally gated)."""

    def builder(*args, **kwargs):
        def run(report):
            if progress is not None:
                report(*progress)
            if gate is not None:
                gate.wait(WAIT_S)
            return payload

        return run

    return builder


# --- Runner lifecycle -------------------------------------------------------


def test_job_goes_queued_running_done_and_persists_the_result(
    ready_project: dict, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = {
        "period_id": "am_peak",
        "scenario": "before",
        "metrics": {"avg_delay_s": 12.0},
        "validation": {"status": "no_data", "level": "turn", "pct_under_5": 0.0, "pairs": []},
    }
    gate = threading.Event()
    monkeypatch.setattr(
        jobs_api,
        "_build_simulate_fn",
        _stub_builder(payload, gate=gate, progress=(37, "evaluating candidate 15/41")),
    )

    response = client.post(
        f"/projects/{ready_project['id']}/simulate", json={"period_id": "am_peak"}
    )
    assert response.status_code == 202, response.text
    job = response.json()
    assert job["kind"] == "simulate"
    assert job["status"] in ("queued", "running")
    assert job["project_id"] == ready_project["id"]
    job_id = job["id"]

    # The worker reports through the jobs row while it runs.
    running = _wait_for_status(job_id, "running")
    assert running["progress"] in (0, 37)
    deadline = time.monotonic() + WAIT_S
    while running["progress"] != 37 and time.monotonic() < deadline:
        running = client.get(f"/jobs/{job_id}").json()
        time.sleep(0.02)
    assert running["progress"] == 37
    assert running["step"] == "evaluating candidate 15/41"
    assert running["result"] is None

    gate.set()
    done = _wait(job_id)
    assert done["status"] == "done"
    assert done["progress"] == 100
    assert done["step"] == "done"
    assert done["error"] is None
    assert done["result"] == payload

    # The same payload is on disk, under the project, keyed by the job id.
    result_path = data_dir / "projects" / ready_project["id"] / "results" / f"{job_id}.json"
    assert result_path.is_file()
    stored = json.loads(result_path.read_text(encoding="utf-8"))
    assert stored["job_id"] == job_id
    assert stored["kind"] == "simulate"
    assert stored["result"] == payload


def test_second_job_for_the_same_project_is_409_job_running(
    ready_project: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = threading.Event()
    started = threading.Event()

    def builder(*args, **kwargs):
        def run(report):
            started.set()
            gate.wait(WAIT_S)
            return {"period_id": "am_peak", "scenario": "before", "metrics": {},
                    "validation": {"status": "no_data", "level": "turn",
                                   "pct_under_5": 0.0, "pairs": []}}

        return run

    monkeypatch.setattr(jobs_api, "_build_simulate_fn", builder)
    first = client.post(
        f"/projects/{ready_project['id']}/simulate", json={"period_id": "am_peak"}
    )
    assert first.status_code == 202, first.text

    try:
        assert started.wait(WAIT_S), "the first job never started"
        second = client.post(
            f"/projects/{ready_project['id']}/simulate", json={"period_id": "am_peak"}
        )
        assert second.status_code == 409
        body = second.json()
        assert body["error"]["code"] == "JOB_RUNNING"
        assert first.json()["id"] in body["error"]["details"][0]
    finally:
        gate.set()

    assert _wait(first.json()["id"])["status"] == "done"


def test_sumo_failure_is_reported_with_its_stderr_tail(
    ready_project: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    def builder(*args, **kwargs):
        def run(report):
            raise SimRunError(1, "Error: Vehicle 'car_0' teleports\nError: give up")

        return run

    monkeypatch.setattr(jobs_api, "_build_simulate_fn", builder)
    response = client.post(
        f"/projects/{ready_project['id']}/simulate", json={"period_id": "am_peak"}
    )
    assert response.status_code == 202, response.text

    failed = _wait(response.json()["id"])
    assert failed["status"] == "failed"
    assert failed["error"]["error"]["code"] == "SUMO_FAILED"
    assert any("teleports" in line for line in failed["error"]["error"]["details"])
    assert failed["result"] is None


def test_internal_failure_is_reported_as_internal_envelope(
    ready_project: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    def builder(*args, **kwargs):
        def run(report):
            raise RuntimeError("something unexpected")

        return run

    monkeypatch.setattr(jobs_api, "_build_optimize_fn", builder)
    response = client.post(f"/projects/{ready_project['id']}/optimize", json={})
    assert response.status_code == 202, response.text

    failed = _wait(response.json()["id"])
    assert failed["status"] == "failed"
    error = failed["error"]["error"]
    assert error["code"] == "INTERNAL"
    assert "RuntimeError: something unexpected" in error["details"]


def test_startup_fails_jobs_left_running_by_a_previous_process(data_dir: Path) -> None:
    db_path = data_dir / "app.db"
    job = db.insert_job(db_path, kind="optimize", project_id="p_deadbeef")
    db.update_job(job["id"], db_path, status="running", progress=42, step="halfway")

    job_runner.startup()  # the lifespan hook: pool + interrupted rows

    row = db.get_job(job["id"], db_path)
    assert row["status"] == "failed"
    assert row["progress"] == 42  # the progress it reached is kept
    error = json.loads(row["error_json"])
    assert "interrupted by restart" in error["error"]["message"]
    # The stale row no longer blocks the project.
    assert job_runner.active_job("p_deadbeef", db_path) is None


# --- Request guards ---------------------------------------------------------


def test_simulate_before_demand_is_409_precondition(project: dict) -> None:
    response = client.post(
        f"/projects/{project['id']}/simulate", json={"period_id": "am_peak"}
    )
    assert response.status_code == 409
    body = response.json()
    assert body["error"]["code"] == "PRECONDITION"
    assert "not ready" in body["error"]["message"]


def test_optimize_with_out_of_range_cycle_is_400_and_creates_no_job(
    ready_project: dict, data_dir: Path
) -> None:
    response = client.post(
        f"/projects/{ready_project['id']}/optimize", json={"cycle_s": 300}
    )
    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == "VALIDATION"
    assert "300" in body["error"]["message"]
    assert "not silently" in body["error"]["message"]  # refused, never clamped
    assert db.list_jobs(None, data_dir / "app.db") == []


def test_unknown_job_is_404(data_dir: Path) -> None:
    response = client.get("/jobs/j_deadbeef")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


# --- Optimize result assembly (real job body, stubbed optimizer) ------------


def _fake_complete_result(period: tuple) -> dict:
    """A shape-valid `optimize_period` "complete" result, without SUMO."""
    period_id, label, start, end = period
    before = {
        "avg_delay_s": 40.0,
        "avg_queue_veh": 3.0,
        "max_queue_veh": 6.0,
        "throughput_vph": 600.0,
        "inserted": 300,
        "completed": 280,
        "teleports": 0,
        "collisions": 0,
    }
    after = {**before, "avg_delay_s": 25.0, "throughput_vph": 640.0}
    return {
        "status": "complete",
        "period_id": period_id,
        "period_label": label,
        "window": f"{start}-{end}",
        "demand_basis": "observed (full)",
        "assumptions": [],
        "weights": {"w1": 1.0, "w2": 1.0, "w3": 0.05},
        "seeds": [3],
        "before": {"label": "before", "metrics_mean": before, "score_mean": 1.0,
                   "score_std": 0.0},
        "after": {"label": "enforcer", "metrics_mean": after, "score_mean": 2.0,
                  "score_std": 0.0},
        "plan": {
            "cycle_s": 64,
            "yellow_s": 3.0,
            "all_red_s": 1.0,
            "cycle_source": "webster",
            "phases": [
                {
                    "name": "Northbound",
                    "green_s": 29,
                    "left_turns": "permitted",
                    "movements": [["201", "-203"]],
                },
                {
                    "name": "Eastbound",
                    "green_s": 27,
                    "left_turns": "permitted",
                    "movements": [["202", "-204"]],
                },
            ],
            "min_green_s": 7,
            "max_cycle_s": 240,
        },
        "phases": [
            {"name": "Northbound", "movements": [["201", "-203"]]},
            {"name": "Eastbound", "movements": [["202", "-204"]]},
        ],
        "validation": {"status": "no_data", "level": "turn", "pct_under_5": 0.0,
                       "pairs": []},
        "cache_hits": 42,
        "wall_time_s": 0.5,
    }


def test_optimize_default_periods_skip_the_no_data_ones(
    project: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload = _upload(project["id"], _am_only_csv())
    assert upload.status_code == 200, upload.text
    statuses = {
        period["id"]: period["status"]
        for period in upload.json()["demand"]["periods"]
    }
    assert statuses == {
        "am_peak": "complete",
        "midday": "no_data",
        "pm_peak": "no_data",
        "night": "no_data",
    }

    called: list[str] = []

    def fake_optimize_period(net_path, plain_prefix, junction_id, rows, period,
                             conf, cache, **kwargs):
        called.append(period[0])
        progress_cb = kwargs.get("progress_cb")
        if progress_cb is not None:
            progress_cb(1, 2, "evaluating candidate 1/2")
            progress_cb(2, 2, "evaluating candidate 2/2")
        return _fake_complete_result(period)

    monkeypatch.setattr(jobs_api, "optimize_period", fake_optimize_period)

    response = client.post(f"/projects/{project['id']}/optimize", json={})
    assert response.status_code == 202, response.text
    done = _wait(response.json()["id"])

    assert done["status"] == "done", done
    result = done["result"]
    assert called == ["am_peak"]  # the no_data periods were never optimized
    assert [plan["period_id"] for plan in result["periods"]] == ["am_peak"]
    plan = result["periods"][0]
    assert plan["kind"] == "enforcer"
    assert "Phase 1: Hold Northbound 29 seconds (all turns allowed)" in plan["text"]
    assert "Phase 2: Hold Eastbound 27 seconds (all turns allowed)" in plan["text"]
    assert plan["objective"] == "min w1*avg_delay + w2*avg_queue - w3*throughput"
    assert [entry["id"] for entry in result["skipped_periods"]] == [
        "midday",
        "pm_peak",
        "night",
    ]
    for entry in result["skipped_periods"]:
        assert "do not invent demand" in entry["message"]
    assert result["cache_hits"] == 42
    assert result["weights"] == {"w1": 1.0, "w2": 1.0, "w3": 0.05}
    assert result["objective"].startswith("min w1*avg_delay")

    # The raw per-period dicts are kept beside the payload for Task 3.8.
    result_path = (
        Path(projects_api.data_root())
        / "projects"
        / project["id"]
        / "results"
        / f"{done['id']}.json"
    )
    stored = json.loads(result_path.read_text(encoding="utf-8"))
    assert stored["raw"][0]["period_id"] == "am_peak"
    # The raw dict keeps everything the plan payload summarises (cache hits,
    # seeds, validation), which is what Task 3.8 replays.
    assert stored["raw"][0]["cache_hits"] == 42
    assert stored["raw"][0]["seeds"] == [3]


# --- T-junction demand at job time (addendum T.1) ---------------------------


def test_job_time_expansion_keeps_the_t_junctions_movements(data_dir: Path) -> None:
    """The jobs re-expand the stored counts with the same movement restriction."""
    with T_JUNCTION_OSM.open("rb") as handle:
        created = client.post(
            "/projects",
            data={"name": "Fixture T-junction"},
            files={"osm_file": ("t_junction.osm.xml", handle, "application/xml")},
        )
    assert created.status_code == 201, created.text
    project = created.json()["project"]

    uploaded = _upload(
        project["id"], SIMPLE_INTERSECTION.read_text(encoding="utf-8")
    )
    assert uploaded.status_code == 200, uploaded.text

    net = load_net(projects_api._net_path(project["id"]))
    counts, _, expanded, _approach_edges, _movements = jobs_api._expanded_demand(
        project, net
    )

    # Without the movement map the stem would gain a through turn here, and the
    # optimize job's flow build would reject a demand the upload accepted.
    assert counts.format == "simple_intersection"
    assert [item.kind for item in expanded.assumptions] == [
        "approach_split",
        "turn_split",
        "turn_split_adjusted",
        "class_all_car",
    ]
    assert not any(row.approach == "N" and row.turn == "T" for row in expanded.rows)
    assert sum(row.count for row in expanded.rows) == 1740


# --- Data-root isolation ----------------------------------------------------


def test_paths_honor_andar_data_dir(
    ready_project: dict, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = {"period_id": "am_peak", "scenario": "before", "metrics": {},
               "validation": {"status": "no_data", "level": "turn",
                              "pct_under_5": 0.0, "pairs": []}}
    monkeypatch.setattr(jobs_api, "_build_simulate_fn", _stub_builder(payload))

    response = client.post(
        f"/projects/{ready_project['id']}/simulate", json={"period_id": "am_peak"}
    )
    assert response.status_code == 202
    done = _wait(response.json()["id"])
    assert done["status"] == "done"

    # Jobs row in <data_root>/app.db, result under <data_root>/projects/...
    assert db.get_job(done["id"], data_dir / "app.db") is not None
    assert (
        data_dir / "projects" / ready_project["id"] / "results" / f"{done['id']}.json"
    ).is_file()
    # The optimizer's run cache is the one that belongs to this data root
    # (never the real data/cache.db).
    assert jobs_api._cache_path() == data_dir / "cache.db"
