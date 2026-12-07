"""Task 3.8: `GET .../results`, `GET .../results/{id}` and `GET .../plans`.

The tests build a real fixture project (multipart `crossing.osm.xml`,
`ANDAR_DATA_DIR` -> pytest's `tmp_path`, exactly like `test_api_demand.py` and
`test_api_jobs.py`) and then write two *finished* jobs into it the way Task 3.7
does: a `jobs` row plus the results wrapper under
``<data_root>/projects/<id>/results/<job_id>.json``.

Why canned results instead of a live optimize: these endpoints are pure readers
of what a job persisted, so the interesting behaviour is the join (which rows
count, which order, which payload) — not SUMO. Real SUMO runs are covered by
the Phase-2 CLI evidence and the Task 3.7 transcript.

The job rows' ``created_at`` is pinned to fixed instants with a direct SQL
update, so "newest first" is a fact of the fixture rather than a race between
two inserts in the same second.
"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.api import projects as projects_api
from app.jobs import runner as job_runner
from app.main import app

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"
FIXTURE_OSM = FIXTURE_DIR / "crossing.osm.xml"

client = TestClient(app)

# Pinned clock values. The optimize job is older than the simulate job, so
# "newest first" and "latest optimize" are different answers in the same list.
OPTIMIZE_AT = "2026-12-07T08:00:00+00:00"
SIMULATE_AT = "2026-12-07T09:00:00+00:00"
OLDER_OPTIMIZE_AT = "2026-12-06T08:00:00+00:00"

# The stamp `plans_payload` puts on every plan of one optimize run.
GENERATED_AT = "2026-12-07T08:15:00+00:00"
OLDER_GENERATED_AT = "2026-12-06T08:15:00+00:00"

PLANS_NOTE = "simulated estimates — validate with field observations"


# --- Canned payloads (docs/api.md `Metrics`, `PlanOutput`) -------------------


def _metrics(delay_s: float, throughput_vph: float) -> dict:
    """A shape-valid `Metrics` object with the two numbers the plan text reports."""
    return {
        "avg_delay_s": delay_s,
        "avg_delay_per_approach": {"N": delay_s, "E": delay_s, "S": delay_s, "W": delay_s},
        "avg_queue_veh": 3.0,
        "max_queue_veh": 6.0,
        "queue_per_approach": {"N": 3.0, "E": 3.0, "S": 3.0, "W": 3.0},
        "throughput_vph": throughput_vph,
        "inserted": 300,
        "completed": 280,
        "teleports": 0,
        "collisions": 0,
        "warmup_s": 300,
        "eval_s": 1800,
        "seeds": [3],
        "score": 12.0,
        "weights": {"w1": 1.0, "w2": 1.0, "w3": 0.05},
    }


def _plan_output(
    period_id: str, period_label: str, window: str, *, generated_at: str
) -> dict:
    """One shape-valid `PlanOutput`, `text` included (Task 2.14's frozen output)."""
    return {
        "period_id": period_id,
        "period_label": period_label,
        "window": window,
        "kind": "enforcer",
        "plan": {
            "cycle_s": 60,
            "yellow_s": 3.0,
            "all_red_s": 1.0,
            "cycle_source": "webster",
            "phases": [
                {
                    "name": "Northbound",
                    "green_s": 26,
                    "left_turns": "permitted",
                    "movements": [["201", "-203"]],
                },
                {
                    "name": "Eastbound",
                    "green_s": 26,
                    "left_turns": "permitted",
                    "movements": [["202", "-204"]],
                },
            ],
            "min_green_s": 7,
            "max_cycle_s": 240,
        },
        "text": (
            "Intersection: Fixture crossing\n"
            f"Period: {window} ({period_label})\n"
            "  Phase 1: Hold Northbound 26 seconds (all turns allowed)\n"
            "  Phase 2: Hold Eastbound 26 seconds (all turns allowed)\n"
            "  Cycle: 60 seconds + 4 seconds clearance per change\n"
            "Expected: avg delay 40s -> 25s (simulated)"
        ),
        "before": _metrics(40.0, 600.0),
        "after": _metrics(25.0, 640.0),
        "improvement": {
            "delay_delta_s": -15.0,
            "queue_delta_veh": 0.0,
            "throughput_delta_vph": 40.0,
        },
        "validation": {
            "status": "no_data",
            "level": "turn",
            "pct_under_5": 0.0,
            "pairs": [],
        },
        "demand_basis": "observed (full)",
        "assumptions": [],
        "objective": "min w1*avg_delay + w2*avg_queue - w3*throughput",
        "weights": {"w1": 1.0, "w2": 1.0, "w3": 0.05},
        "generated_at": generated_at,
    }


def _optimize_payload(generated_at: str = GENERATED_AT) -> dict:
    """`POST /optimize`'s done-result for two complete periods."""
    return {
        "periods": [
            _plan_output("am_peak", "AM Peak", "07:00-09:00", generated_at=generated_at),
            _plan_output("pm_peak", "PM Peak", "16:00-18:00", generated_at=generated_at),
        ],
        "skipped_periods": [],
        "cache_hits": 3,
        "wall_time_s": 12.3,
        "objective": "min w1*avg_delay + w2*avg_queue - w3*throughput",
        "weights": {"w1": 1.0, "w2": 1.0, "w3": 0.05},
    }


def _simulate_payload() -> dict:
    """`POST /simulate`'s done-result for one period."""
    return {
        "period_id": "am_peak",
        "scenario": "before",
        "metrics": _metrics(40.0, 600.0),
        "validation": {
            "status": "no_data",
            "level": "turn",
            "pct_under_5": 0.0,
            "pairs": [],
        },
    }


# --- Storage helpers (what Task 3.7 writes) ---------------------------------


def _store_result(
    project_id: str,
    data_dir: Path,
    *,
    kind: str,
    payload: dict,
    created_at: str,
) -> str:
    """Persist one finished job exactly as the runner does; return its job id.

    Row first, then the wrapper file the runner writes, then the row flipped to
    ``done`` with that file's path — and finally the row's clock pinned to
    ``created_at`` so ordering assertions are deterministic.
    """
    db_path = data_dir / "app.db"
    job = db.insert_job(db_path, kind=kind, project_id=project_id)
    result_path = job_runner.results_dir(project_id, data_dir) / f"{job['id']}.json"
    result_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.write_text(
        json.dumps(
            {
                "job_id": job["id"],
                "kind": kind,
                "project_id": project_id,
                "completed_at": created_at,
                "result": payload,
                "raw": None,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    db.update_job(
        job["id"],
        db_path,
        status="done",
        progress=100,
        step="done",
        result_path=str(result_path),
    )
    with db.connect(db_path) as connection:
        connection.execute(
            "UPDATE jobs SET created_at = ?, updated_at = ? WHERE id = ?",
            (created_at, created_at, job["id"]),
        )
    return job["id"]


# --- Fixtures ---------------------------------------------------------------


@pytest.fixture()
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Scratch data root: app.db, project folders and results live here."""
    monkeypatch.setenv(projects_api.DATA_DIR_ENV, str(tmp_path))
    return tmp_path


@pytest.fixture()
def project(data_dir: Path) -> dict:
    """A freshly built fixture project with no jobs yet."""
    with FIXTURE_OSM.open("rb") as handle:
        response = client.post(
            "/projects",
            data={"name": "Fixture crossing"},
            files={"osm_file": ("crossing.osm.xml", handle, "application/xml")},
        )
    assert response.status_code == 201, response.text
    return response.json()["project"]


@pytest.fixture()
def seeded(project: dict, data_dir: Path) -> dict:
    """The project plus one finished simulate result and one optimize result."""
    optimize_payload = _optimize_payload()
    simulate_payload = _simulate_payload()
    return {
        "project": project,
        "optimize_payload": optimize_payload,
        "simulate_payload": simulate_payload,
        "optimize_id": _store_result(
            project["id"],
            data_dir,
            kind="optimize",
            payload=optimize_payload,
            created_at=OPTIMIZE_AT,
        ),
        "simulate_id": _store_result(
            project["id"],
            data_dir,
            kind="simulate",
            payload=simulate_payload,
            created_at=SIMULATE_AT,
        ),
    }


# --- GET /projects/{id}/results ---------------------------------------------


def test_results_lists_both_newest_first_with_kinds_and_periods(seeded: dict) -> None:
    project_id = seeded["project"]["id"]

    response = client.get(f"/projects/{project_id}/results")

    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert [entry["id"] for entry in results] == [
        seeded["simulate_id"],
        seeded["optimize_id"],
    ]
    assert [entry["kind"] for entry in results] == ["simulate", "optimize"]
    # simulate -> its single period; optimize -> its plans' periods, in order.
    assert results[0]["periods"] == ["am_peak"]
    assert results[1]["periods"] == ["am_peak", "pm_peak"]
    assert results[0]["created_at"].startswith("2026-12-07T09:00:00")
    assert results[1]["created_at"].startswith("2026-12-07T08:00:00")
    assert set(results[0]) == {"id", "kind", "created_at", "periods"}


# --- GET /projects/{id}/results/{result_id} ---------------------------------


def test_each_stored_result_payload_is_returned_verbatim(seeded: dict) -> None:
    project_id = seeded["project"]["id"]

    for result_id, payload in (
        (seeded["optimize_id"], seeded["optimize_payload"]),
        (seeded["simulate_id"], seeded["simulate_payload"]),
    ):
        response = client.get(f"/projects/{project_id}/results/{result_id}")
        assert response.status_code == 200, response.text
        assert response.json() == payload


# --- GET /projects/{id}/plans -----------------------------------------------


def test_plans_returns_the_latest_optimize_plans_and_the_note(seeded: dict) -> None:
    project_id = seeded["project"]["id"]

    response = client.get(f"/projects/{project_id}/plans")

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"generated_at", "plans", "note"}
    assert body["plans"] == seeded["optimize_payload"]["periods"]
    assert [plan["period_id"] for plan in body["plans"]] == ["am_peak", "pm_peak"]
    assert body["plans"][0]["text"].startswith("Intersection: Fixture crossing")
    assert body["note"] == PLANS_NOTE
    assert body["generated_at"].startswith("2026-12-07T08:15:00")


def test_plans_picks_the_newest_optimize_result(project: dict, data_dir: Path) -> None:
    project_id = project["id"]
    older = _optimize_payload(generated_at=OLDER_GENERATED_AT)
    newer = _optimize_payload(generated_at=GENERATED_AT)
    older_id = _store_result(
        project_id,
        data_dir,
        kind="optimize",
        payload=older,
        created_at=OLDER_OPTIMIZE_AT,
    )
    newer_id = _store_result(
        project_id,
        data_dir,
        kind="optimize",
        payload=newer,
        created_at=OPTIMIZE_AT,
    )

    response = client.get(f"/projects/{project_id}/plans")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["plans"] == newer["periods"]
    assert body["generated_at"].startswith("2026-12-07T08:15:00")
    # The older run is still listable — only the *recommendation* is latest-only.
    listed = client.get(f"/projects/{project_id}/results").json()["results"]
    assert [entry["id"] for entry in listed] == [newer_id, older_id]
    assert [entry["kind"] for entry in listed] == ["optimize", "optimize"]


def test_plans_is_404_when_only_a_simulation_has_run(
    project: dict, data_dir: Path
) -> None:
    _store_result(
        project["id"],
        data_dir,
        kind="simulate",
        payload=_simulate_payload(),
        created_at=SIMULATE_AT,
    )

    response = client.get(f"/projects/{project['id']}/plans")

    assert response.status_code == 404, response.text
    error = response.json()["error"]
    assert error["code"] == "NOT_FOUND"
    assert error["message"] == "no optimization has run yet"


# --- Unknown ids ------------------------------------------------------------


def test_unknown_project_and_result_ids_are_404_envelopes(
    seeded: dict, data_dir: Path
) -> None:
    project_id = seeded["project"]["id"]

    for path in (
        "/projects/p_deadbeef/results",
        "/projects/p_deadbeef/results/r_deadbeef",
        "/projects/p_deadbeef/plans",
    ):
        response = client.get(path)
        assert response.status_code == 404, path
        assert response.json()["error"]["code"] == "NOT_FOUND"

    response = client.get(f"/projects/{project_id}/results/r_deadbeef")
    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "NOT_FOUND"
    assert "r_deadbeef" in error["message"]

    # Another project exists, but this result id belongs to the first one: the
    # id alone must not expose a result across projects.
    other = db.create_project(
        data_dir / "app.db", name="Another crossing", source="osm_file"
    )
    response = client.get(f"/projects/{other['id']}/results/{seeded['simulate_id']}")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"
    response = client.get(f"/projects/{other['id']}/results")
    assert response.status_code == 200
    assert response.json() == {"results": []}
