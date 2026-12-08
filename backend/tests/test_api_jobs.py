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
import shutil
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config, db
from app.api import jobs as jobs_api
from app.api import projects as projects_api
from app.jobs import runner as job_runner
from app.main import app
from app.optimize.evaluate import _movement_counts
from app.optimize.baseline import Baseline
from app.optimize.optimizer import effective_junction_id, optimize_period
from app.sim.build_net import PLAIN_SUFFIXES
from app.sim.curation import (
    EdgeCuration,
    arm_token_map,
    default_intersection,
    intersection_path,
    movements as curated_movements,
    save_intersection,
)
from app.sim.metrics import summarize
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


def test_optimize_with_out_of_range_min_hold_is_400_and_creates_no_job(
    ready_project: dict, data_dir: Path
) -> None:
    response = client.post(
        f"/projects/{ready_project['id']}/optimize", json={"min_hold_s": 50}
    )
    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == "VALIDATION"
    assert "7-40 s range" in body["error"]["message"]
    assert "not silently" in body["error"]["message"]
    assert db.list_jobs(None, data_dir / "app.db") == []


def test_optimize_with_infeasible_hold_inside_a_fixed_cycle_is_400(
    ready_project: dict, data_dir: Path
) -> None:
    """4 phases × (20 s hold + 4 s clearance) = 96 s cannot fit a 45 s cycle."""
    response = client.post(
        f"/projects/{ready_project['id']}/optimize",
        json={"min_hold_s": 20, "cycle_s": 45},
    )
    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == "VALIDATION"
    assert body["error"]["message"] == (
        "minimum hold 20 s does not fit 4 phases within a 45 s cycle — "
        "lower the hold or raise the cycle"
    )
    assert db.list_jobs(None, data_dir / "app.db") == []


def test_optimize_passes_the_minimum_hold_to_the_optimizer(
    ready_project: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict = {}

    def fake_optimize_period(net_path, plain_prefix, junction_id, rows, period,
                             conf, cache, **kwargs):
        seen.update(kwargs)
        return _fake_complete_result(period)

    monkeypatch.setattr(jobs_api, "optimize_period", fake_optimize_period)

    response = client.post(
        f"/projects/{ready_project['id']}/optimize",
        json={"periods": ["am_peak"], "min_hold_s": 20},
    )
    assert response.status_code == 202, response.text
    done = _wait(response.json()["id"])
    assert done["status"] == "done", done
    assert seen["min_hold_s"] == 20


def test_optimize_with_bad_entered_greens_is_400_and_creates_no_job(
    ready_project: dict, data_dir: Path
) -> None:
    """The entered plan must match the derived phases: 4 here, not 2."""
    response = client.post(
        f"/projects/{ready_project['id']}/optimize",
        json={
            "periods": ["am_peak"],
            "baseline": {"mode": "entered", "greens": [40, 30]},
        },
    )
    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == "VALIDATION"
    assert body["error"]["message"] == (
        "baseline mode 'entered' needs 4 green durations (one per phase), got 2"
    )
    assert db.list_jobs(None, data_dir / "app.db") == []


def test_optimize_with_out_of_range_entered_green_is_400(
    ready_project: dict, data_dir: Path
) -> None:
    response = client.post(
        f"/projects/{ready_project['id']}/optimize",
        json={
            "periods": ["am_peak"],
            "baseline": {"mode": "entered", "greens": [40, 30, 20, 0]},
        },
    )
    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == "VALIDATION"
    assert body["error"]["message"] == (
        "entered green for phase 4 is 0 s — each green must be 1-120 s"
    )
    assert db.list_jobs(None, data_dir / "app.db") == []


def test_optimize_with_unknown_baseline_mode_is_400(
    ready_project: dict, data_dir: Path
) -> None:
    response = client.post(
        f"/projects/{ready_project['id']}/optimize",
        json={"periods": ["am_peak"], "baseline": {"mode": "guess"}},
    )
    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == "VALIDATION"
    assert body["error"]["message"] == (
        "unknown baseline mode 'guess'; expected one of "
        "unregulated, imported, entered"
    )
    assert db.list_jobs(None, data_dir / "app.db") == []


def test_optimize_default_baseline_is_unregulated_and_entered_passes_through(
    ready_project: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list = []

    def fake_optimize_period(net_path, plain_prefix, junction_id, rows, period,
                             conf, cache, **kwargs):
        seen.append(kwargs.get("baseline"))
        return _fake_complete_result(period)

    monkeypatch.setattr(jobs_api, "optimize_period", fake_optimize_period)

    # No baseline field: the server's own default applies.
    response = client.post(
        f"/projects/{ready_project['id']}/optimize",
        json={"periods": ["am_peak"]},
    )
    assert response.status_code == 202, response.text
    assert _wait(response.json()["id"])["status"] == "done"
    assert seen[-1] == Baseline()

    # An entered plan is validated and handed to the optimizer unchanged.
    response = client.post(
        f"/projects/{ready_project['id']}/optimize",
        json={
            "periods": ["am_peak"],
            "baseline": {"mode": "entered", "greens": [40, 30, 20, 10]},
        },
    )
    assert response.status_code == 202, response.text
    assert _wait(response.json()["id"])["status"] == "done"
    assert seen[-1] == Baseline(mode="entered", greens=(40, 30, 20, 10))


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


# --- A curated diagonal arm at job time (addendum D.1 / curation N9) --------


class _CannedRunner:
    """Injected runner: fixed metrics, no SUMO (the label plumbing is the test)."""

    def __call__(
        self, net_path, routes_path, additional_paths, out_dir, seed, end_s
    ) -> dict:
        return {
            "avg_delay_s": 12.0,
            "avg_queue_veh": 1.0,
            "throughput_vph": 500.0,
            "max_queue_veh": 2.0,
            "inserted": 300,
            "completed": 250,
            "teleports": 0,
            "collisions": 0,
        }


def _diagonal_project(data_dir: Path, diagonal_arm_net: Path) -> dict:
    """A project on the diagonal-arm net, with its plain files for the rebuild."""
    created = db.create_project(
        data_dir / "app.db", name="Diagonal crossing", source="osm_file"
    )
    project = db.update_project(
        created["id"], data_dir / "app.db", junction_id="1", status="network_ready"
    )
    project_dir = data_dir / "projects" / project["id"]
    net_path = project_dir / "net" / "net.net.xml"
    net_path.parent.mkdir(parents=True)
    net_path.write_bytes(diagonal_arm_net.read_bytes())

    # The enforcer variant is rebuilt from the plain files, exactly as a project
    # imported from OSM carries them (`build_from_osm` writes `<net>/plain/base`).
    source_dir = diagonal_arm_net.parent / "diagonal"
    plain_dir = project_dir / "net" / "plain"
    plain_dir.mkdir(parents=True, exist_ok=True)
    for suffix in PLAIN_SUFFIXES:
        source = source_dir / f"diagonal.{suffix}.xml"
        if source.is_file():
            shutil.copy2(source, plain_dir / f"base.{suffix}.xml")
    return project


def test_optimize_job_accepts_a_curated_diagonal_arm(
    data_dir: Path, diagonal_arm_net: Path
) -> None:
    """A named diagonal arm is labelled by its edge id, never refused.

    Reproduces the live failure: on a junction with an arm outside the cardinal
    windows, the stored curation names the arm, the upload succeeds, and then the
    optimize path re-expands the demand and sums metrics — the non-curation
    helpers (`flows`, `metrics`, `permissions`, `turns_by_approach`) used to
    raise ``ValueError: bearing ... is not within a cardinal compass window``.
    """
    project = _diagonal_project(data_dir, diagonal_arm_net)
    project_dir = data_dir / "projects" / project["id"]
    net_path = project_dir / "net" / "net.net.xml"

    net = load_net(net_path)
    document = default_intersection(net, center_junctions="1")
    save_intersection(
        intersection_path(project_dir),
        replace(
            document,
            edges={
                **document.edges,
                "201": EdgeCuration(name="Junk Road", role="entering"),
            },
        ),
    )

    uploaded = _upload(project["id"], SIMPLE_INTERSECTION.read_text(encoding="utf-8"))
    assert uploaded.status_code == 200, uploaded.text

    # 1. The job's demand re-expansion labels the diagonal arm by its curated
    #    name; no compass label is invented for it.
    counts, _meta, expanded, approach_edges, _movements = jobs_api._expanded_demand(
        project, load_net(net_path)
    )
    assert approach_edges == {
        "Junk Road": "201",
        "E": "202",
        "S": "203",
        "W": "204",
    }
    assert {row.approach for row in expanded.rows} <= set(approach_edges)
    assert any(row.approach == "Junk Road" for row in expanded.rows)

    # 2. The optimizer runs the whole period on that demand (fake runner: no SUMO;
    #    the flows build, phase split and metric averaging are all real).
    result = optimize_period(
        net_path,
        project_dir / "net" / "plain" / "base",
        "1",
        expanded.rows,
        jobs_api._period_tuple("am_peak"),
        config,
        None,
        runner=_CannedRunner(),
        demand_format=counts.format,
        assumptions=expanded.assumptions,
    )
    assert result["status"] == "complete", result
    assert [phase["name"] for phase in result["phases"]] == [
        "Eastbound",
        "Southbound",
        "Westbound",
        "Junk Road",
    ]
    kept = {
        edge_id
        for phase in result["phases"]
        for movement in phase["movements"]
        for edge_id in movement
    }
    assert kept == {
        "201",
        "202",
        "203",
        "204",
        "-201",
        "-202",
        "-203",
        "-204",
    }

    # 3. The real metric attribution tolerates the same net: the diagonal arm is
    #    keyed by its edge id (the only name it has) instead of raising.
    def output(name: str, document: str) -> Path:
        path = data_dir / name
        path.write_text(document, encoding="utf-8")
        return path

    out = {
        "tripinfo": output(
            "tripinfo.xml",
            '<?xml version="1.0" encoding="UTF-8"?><tripinfos>'
            '<tripinfo id="v1" depart="10.00" timeLoss="20.00"/></tripinfos>',
        ),
        "vehroute": output(
            "vehroute.xml",
            '<?xml version="1.0" encoding="UTF-8"?><routes>'
            '<vehicle id="v1" depart="10.00"><route edges="201 -203"/></vehicle>'
            "</routes>",
        ),
        "queue": output(
            "queue.xml",
            '<?xml version="1.0" encoding="UTF-8"?><queue-export>'
            '<data timestep="10.00"><lanes>'
            '<lane id="201_0" queueing_length="5.00"/>'
            "</lanes></data></queue-export>",
        ),
        "stats": output(
            "stats.xml",
            '<?xml version="1.0" encoding="UTF-8"?><statistics>'
            '<vehicles loaded="1" inserted="1" running="0" waiting="0"/>'
            '<teleports total="0" jam="0" yield="0" wrongLane="0"/>'
            '<safety collisions="0" emergencyStops="0" emergencyBraking="0"/>'
            '<vehicleTripStatistics count="1" waitingTime="2.00" timeLoss="20.00"/>'
            "</statistics>",
        ),
    }
    kept_edges = {"201", "202", "203", "204", "-201", "-202", "-203", "-204"}
    metrics = summarize(net_path, "1", out, 0, 600, 600, kept_edges=kept_edges)
    assert set(metrics["queue_per_approach"]) == {"E", "S", "W", "201"}
    assert metrics["avg_delay_per_approach"] == {"201": 20.0}
    assert _movement_counts(out["vehroute"], 0, net_path, "1", kept_edges) == {
        ("201", "T"): 1
    }

    # 4. The curated token map makes the curated name the canonical key on the
    #    metrics side too (the other half of the observed/simulated seam).
    named_document = replace(
        document,
        edges={**document.edges, "201": EdgeCuration(name="Junk Road", role="entering")},
    )
    names = arm_token_map(load_net(net_path), named_document)
    named = summarize(
        net_path,
        "1",
        out,
        0,
        600,
        600,
        kept_edges=kept_edges,
        approach_names=names,
    )
    assert named["avg_delay_per_approach"] == {"Junk Road": 20.0}
    assert set(named["queue_per_approach"]) == {"Junk Road", "E", "S", "W"}
    assert _movement_counts(
        out["vehroute"], 0, net_path, "1", kept_edges, approach_names=names
    ) == {("Junk Road", "T"): 1}


# --- Curation centre vs the project's legacy junction_id --------------------


def test_optimize_job_uses_the_curation_centre_not_the_project_row(
    project: dict, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stored curation's centre wins over the project row's ``junction_id``.

    Reproduces the live failure: the row held junction ``8430330724`` while the
    human had curated ``378702888``, so the default phases were derived from the
    curation but ``validate_phases`` was called with the legacy row and raised
    ``PhaseValidationError: movement ... does not exist at junction ...``.
    Here the row is deliberately pointed at another real node (``"101"``, the
    fixture's north arm end) while the curation is centred on ``"1"``.
    """
    db_path = data_dir / "app.db"
    project_dir = data_dir / "projects" / project["id"]
    net_path = project_dir / "net" / "net.net.xml"
    net = load_net(net_path)

    # The human's decision: the intersection is junction "1".
    document = default_intersection(net, center_junctions="1")
    save_intersection(intersection_path(project_dir), document)

    # The legacy row still says something else (a real node, so a wrong row is
    # not caught by an "unknown junction" check — it is caught by precedence).
    db.update_project(project["id"], db_path, junction_id="101")
    project = db.get_project(project["id"], db_path)
    assert project["junction_id"] == "101"

    # 1. Precedence itself, before any job machinery.
    assert effective_junction_id(project, net) == "1"

    uploaded = _upload(project["id"], SIMPLE_INTERSECTION.read_text(encoding="utf-8"))
    assert uploaded.status_code == 200, uploaded.text
    summary = jobs_api._stored_summary(project["id"])
    assert summary is not None

    seen: list[str] = []

    def fake_optimize_period(
        net_path, plain_prefix, junction_id, rows, period, conf, cache, **kwargs
    ):
        seen.append(junction_id)
        return optimize_period(
            net_path,
            plain_prefix,
            junction_id,
            rows,
            period,
            conf,
            cache,
            runner=_CannedRunner(),
            **kwargs,
        )

    monkeypatch.setattr(jobs_api, "optimize_period", fake_optimize_period)

    # 2. The real job body runs the real optimizer (canned runner, no SUMO):
    #    flows, phase derivation and TLS writing are all exercised.
    job_fn = jobs_api._build_optimize_fn(
        project, summary, ["am_peak"], [3], None, {}
    )
    outcome = job_fn(lambda _pct, _message: None)

    assert seen == ["1"], "the job must optimize the curated centre"
    assert outcome.payload["skipped_periods"] == []
    raw = outcome.raw[0]
    assert raw["status"] == "complete", raw
    expected = {
        (movement.from_edge_id, movement.to_edge_id)
        for movement in curated_movements(document, net)
    }
    used = {
        tuple(movement)
        for phase in raw["phases"]
        for movement in phase["movements"]
    }
    # The phases serve the centre's movements (a legacy-row run would have
    # failed before this point with PhaseValidationError).
    assert used and used <= expected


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
