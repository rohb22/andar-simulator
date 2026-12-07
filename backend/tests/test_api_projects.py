"""Task 3.3: project create/list/detail, junction select and the Overpass guards.

The network build is the only slow part; the tests work from fixtures — the
committed `backend/tests/fixtures/crossing.osm.xml`, plus the inline
two-intersection OSM written below for the junction-switch test — so **no
Overpass call is made anywhere**: the live bbox route is verified manually once
in Phase 5, as the task specifies.

Isolation: `ANDAR_DATA_DIR` is pointed at pytest's ``tmp_path`` for every test.
`app.api.projects.data_root()` reads the variable per call, so the SQLite file
and every project folder land in the temp dir — the real ``data/`` is never
touched (the last test asserts exactly that wiring).
"""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.api import projects as projects_api
from app.main import app

FIXTURE_OSM = Path(__file__).resolve().parent / "fixtures" / "crossing.osm.xml"
SIMPLE_COUNTS = (
    Path(__file__).resolve().parent / "fixtures" / "demand_simple.csv"
)

# A two-intersection network written here (not committed) so the junction-switch
# test can use two REAL junctions of one network. The committed crossing fixture
# has a single intersection, so it cannot exercise the "different junction"
# path without inventing an id. Both junctions below are four-arm crosses (the
# simple-intersection expansion needs every L/T/R movement to exist), joined by
# a short link road.
TWO_JUNCTION_OSM = """<?xml version='1.0' encoding='utf-8'?>
<osm version="0.6" generator="andar-fixture">
  <node id="1" lat="14.40930" lon="121.04750" version="1" />
  <node id="2" lat="14.40930" lon="121.04955" version="1" />
  <node id="101" lat="14.40930" lon="121.04545" version="1" />
  <node id="102" lat="14.40930" lon="121.05160" version="1" />
  <node id="103" lat="14.41110" lon="121.04750" version="1" />
  <node id="104" lat="14.40750" lon="121.04750" version="1" />
  <node id="105" lat="14.41110" lon="121.04955" version="1" />
  <node id="106" lat="14.40750" lon="121.04955" version="1" />
  <way id="201" version="1">
    <nd ref="101" />
    <nd ref="1" />
    <tag k="highway" v="residential" />
    <tag k="name" v="West Arm" />
  </way>
  <way id="202" version="1">
    <nd ref="102" />
    <nd ref="2" />
    <tag k="highway" v="residential" />
    <tag k="name" v="East Arm" />
  </way>
  <way id="203" version="1">
    <nd ref="103" />
    <nd ref="1" />
    <tag k="highway" v="residential" />
    <tag k="name" v="North Arm" />
  </way>
  <way id="204" version="1">
    <nd ref="104" />
    <nd ref="1" />
    <tag k="highway" v="residential" />
    <tag k="name" v="South Arm" />
  </way>
  <way id="205" version="1">
    <nd ref="1" />
    <nd ref="2" />
    <tag k="highway" v="residential" />
    <tag k="name" v="Link Road" />
  </way>
  <way id="206" version="1">
    <nd ref="105" />
    <nd ref="2" />
    <tag k="highway" v="residential" />
    <tag k="name" v="North Arm" />
  </way>
  <way id="207" version="1">
    <nd ref="106" />
    <nd ref="2" />
    <tag k="highway" v="residential" />
    <tag k="name" v="South Arm" />
  </way>
</osm>
"""

client = TestClient(app)


@pytest.fixture()
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Scratch data root: the db and all project folders live here, not in data/."""
    monkeypatch.setenv(projects_api.DATA_DIR_ENV, str(tmp_path))
    return tmp_path


def _is_utc_iso(timestamp: str) -> bool:
    """Pydantic renders aware UTC datetimes with ``Z``; the store writes ``+00:00``."""
    return timestamp.endswith("+00:00") or timestamp.endswith("Z")


def _create_from_fixture(name: str = "Fixture crossing") -> dict:
    """POST the fixture `.osm.xml` as multipart and return the 201 body."""
    with FIXTURE_OSM.open("rb") as handle:
        response = client.post(
            "/projects",
            data={"name": name},
            files={"osm_file": ("crossing.osm.xml", handle, "application/xml")},
        )
    assert response.status_code == 201, response.text
    return response.json()


def _create_from_osm_text(name: str, osm_text: str) -> dict:
    """POST an inline OSM XML document and return the 201 body."""
    response = client.post(
        "/projects",
        data={"name": name},
        files={
            "osm_file": (
                "network.osm.xml",
                osm_text.encode("utf-8"),
                "application/xml",
            )
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _upload_simple_counts(project_id: str):
    """Upload the simple-intersection counts, which suit any junction's arms."""
    return client.post(
        f"/projects/{project_id}/demand",
        files={
            "csv_file": (
                "demand_simple.csv",
                SIMPLE_COUNTS.read_bytes(),
                "text/csv",
            )
        },
    )


def _status(project_id: str) -> str:
    """The project's stored status, read back through the API."""
    return client.get(f"/projects/{project_id}").json()["project"]["status"]


# --- Create -----------------------------------------------------------------


def test_create_from_osm_upload_builds_network_and_picks_junction(
    data_dir: Path,
) -> None:
    body = _create_from_fixture()

    project = body["project"]
    assert re.fullmatch(r"p_[0-9a-f]{8}", project["id"])
    assert project["name"] == "Fixture crossing"
    assert project["source"] == "osm_file"
    assert project["status"] == "network_ready"
    # The fixture's only real intersection: node "1" with four incoming arms.
    assert project["junction_id"] == "1"
    assert _is_utc_iso(project["created_at"])

    candidates = body["junction_candidates"]
    assert candidates, "the created network must expose junction candidates"
    assert candidates[0]["id"] == "1"
    assert candidates[0]["incoming_edges"] == 4
    assert candidates[0]["junction_type"] == "priority"
    # Top five at most (docs/api.md); every dead-end arm is excluded.
    assert len(candidates) <= 5
    assert all(candidate["incoming_edges"] >= 2 for candidate in candidates)

    # Files really landed under the scratch data root.
    project_dir = data_dir / "projects" / project["id"]
    raw_osm = project_dir / "osm" / "raw.osm.xml"
    net_file = project_dir / "net" / "net.net.xml"
    assert raw_osm.exists()
    assert raw_osm.read_text(encoding="utf-8") == FIXTURE_OSM.read_text(
        encoding="utf-8"
    )
    assert net_file.exists()
    plain_prefix = project_dir / "net" / "plain" / "base"
    for suffix in ("nod", "edg", "con", "tll", "typ"):
        assert Path(f"{plain_prefix}.{suffix}.xml").exists(), suffix

    # And the project row is in the scratch db, not in data/app.db.
    assert (data_dir / "app.db").exists()
    stored = client.get(f"/projects/{project['id']}").json()["project"]
    assert stored == project


# --- List and detail --------------------------------------------------------


def test_list_and_detail_and_unknown_project(data_dir: Path) -> None:
    assert client.get("/projects").json() == {"projects": []}

    created = _create_from_fixture()["project"]

    listed = client.get("/projects")
    assert listed.status_code == 200
    assert listed.json() == {"projects": [created]}

    detail = client.get(f"/projects/{created['id']}")
    assert detail.status_code == 200
    assert detail.json() == {"project": created}

    missing = client.get("/projects/p_deadbeef")
    assert missing.status_code == 404
    assert missing.json() == {
        "error": {
            "code": "NOT_FOUND",
            "message": "no project has the id 'p_deadbeef'",
            "details": [],
        }
    }


# --- Junction selection -----------------------------------------------------


def test_select_junction_validates_against_the_built_network(data_dir: Path) -> None:
    created = _create_from_fixture()["project"]

    # Selecting the already-chosen junction is a no-op that still returns it.
    same = client.post(
        f"/projects/{created['id']}/junction", json={"junction_id": "1"}
    )
    assert same.status_code == 200
    assert same.json()["project"]["junction_id"] == "1"
    assert same.json()["project"]["status"] == "network_ready"
    # A no-op never claims demand was cleared (docs/api.md).
    assert "note" not in same.json()

    # A node that exists but is a dead end is not an intersection: 400 listing
    # the ids the client may choose from.
    bogus = client.post(
        f"/projects/{created['id']}/junction", json={"junction_id": "101"}
    )
    assert bogus.status_code == 400
    body = bogus.json()
    assert body["error"]["code"] == "VALIDATION"
    assert "101" in body["error"]["message"]
    assert any("valid junction ids: 1" in detail for detail in body["error"]["details"])

    # Unknown project id -> 404 envelope, even for a perfectly shaped body.
    missing = client.post("/projects/p_deadbeef/junction", json={"junction_id": "1"})
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"

    # An empty junction id is rejected by the shared validation handler.
    empty = client.post(f"/projects/{created['id']}/junction", json={"junction_id": ""})
    assert empty.status_code == 400
    assert empty.json()["error"]["code"] == "VALIDATION"


# --- Junction switch clears demand ------------------------------------------


def test_switching_to_a_different_junction_clears_the_stored_demand(
    data_dir: Path,
) -> None:
    """A different junction invalidates the demand; the same one does not.

    The committed fixture is a single intersection, so this builds a real
    two-intersection network (``TWO_JUNCTION_OSM``): ids ``"1"`` and ``"2"`` are
    the junctions netconvert derived from it, not invented values.
    """
    created = _create_from_osm_text("Two crossings", TWO_JUNCTION_OSM)
    project = created["project"]
    ids = [candidate["id"] for candidate in created["junction_candidates"]]
    assert ids[:2] == ["1", "2"]
    assert project["junction_id"] == "1"

    uploaded = _upload_simple_counts(project["id"])
    assert uploaded.status_code == 200, uploaded.text
    assert _status(project["id"]) == "demand_ready"
    demand_dir = data_dir / "projects" / project["id"] / "demand"
    for name in ("counts.csv", "counts.json", "upload_meta.json", "summary.json"):
        assert (demand_dir / name).is_file(), name

    switched = client.post(
        f"/projects/{project['id']}/junction", json={"junction_id": "2"}
    )
    assert switched.status_code == 200, switched.text
    body = switched.json()
    assert body["note"] == (
        "target junction changed — demand cleared; "
        "re-upload counts for the new junction"
    )
    assert body["project"]["junction_id"] == "2"
    assert body["project"]["status"] == "network_ready"
    # Every demand artefact is gone, so nothing is read against the old
    # junction's labels, and the demand endpoint reports no demand.
    assert not any(
        (demand_dir / name).exists()
        for name in ("counts.csv", "counts.json", "upload_meta.json", "summary.json")
    )
    assert client.get(f"/projects/{project['id']}/demand").status_code == 404

    # Re-upload for the new junction, then select the SAME junction: it is a
    # no-op — the demand stays, the status stays, and no note is returned.
    again = _upload_simple_counts(project["id"])
    assert again.status_code == 200, again.text
    noop = client.post(
        f"/projects/{project['id']}/junction", json={"junction_id": "2"}
    )
    assert noop.status_code == 200
    assert "note" not in noop.json()
    assert noop.json()["project"]["status"] == "demand_ready"
    assert (demand_dir / "summary.json").is_file()
    assert client.get(f"/projects/{project['id']}/demand").status_code == 200


# --- Duplicate names and the area guard -------------------------------------


def test_duplicate_project_names_are_allowed(data_dir: Path) -> None:
    first = _create_from_fixture("Same name")["project"]
    second = _create_from_fixture("Same name")["project"]

    assert first["id"] != second["id"]
    assert first["name"] == second["name"] == "Same name"

    listed = client.get("/projects").json()["projects"]
    # Same-second creations tie on created_at, so the store breaks the tie by
    # id (Task 3.2); both rows must still be listed exactly once.
    assert sorted(project["id"] for project in listed) == sorted(
        [first["id"], second["id"]]
    )
    assert {project["name"] for project in listed} == {"Same name"}


def test_bbox_area_guard_returns_area_too_large_without_network_access(
    data_dir: Path,
) -> None:
    # One whole degree is thousands of km² — the guard must refuse it before any
    # request leaves the process (that is why this test needs no Overpass stub).
    response = client.post(
        "/projects",
        json={
            "name": "Too big",
            "bbox": {
                "min_lon": 121.0,
                "min_lat": 14.0,
                "max_lon": 122.0,
                "max_lat": 15.0,
            },
        },
    )

    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == "AREA_TOO_LARGE"
    assert "0.5 km²" in body["error"]["message"]
    assert body["error"]["details"] == []
    # Nothing was created.
    assert client.get("/projects").json() == {"projects": []}


# --- Isolation --------------------------------------------------------------


def test_data_root_is_redirected_by_the_environment(data_dir: Path) -> None:
    # The whole test module relies on this: the env var, not config.DATA_DIR,
    # decides where projects and the db live.
    assert projects_api.data_root() == data_dir
    assert projects_api._db_path() == data_dir / "app.db"
    assert projects_api._project_dir("p_00000000") == data_dir / "projects" / "p_00000000"


# --- Delete -----------------------------------------------------------------


def test_delete_removes_project_row_folder_and_jobs(data_dir: Path) -> None:
    project = _create_from_fixture()["project"]
    db_path = data_dir / "app.db"
    job = db.insert_job(db_path, kind="simulate", project_id=project["id"])
    db.update_job(job["id"], db_path, status="failed")

    project_dir = data_dir / "projects" / project["id"]
    assert project_dir.is_dir()
    assert (project_dir / "net" / "net.net.xml").is_file()

    response = client.delete(f"/projects/{project['id']}")

    assert response.status_code == 204
    assert response.content == b""
    # Gone from the API, the disk and both tables.
    missing = client.get(f"/projects/{project['id']}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"
    assert not project_dir.exists()
    assert db.get_project(project["id"], db_path) is None
    assert db.list_jobs(project["id"], db_path) == []
    assert client.get("/projects").json() == {"projects": []}


def test_delete_unknown_project_is_404_not_found(data_dir: Path) -> None:
    response = client.delete("/projects/p_deadbeef")

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "NOT_FOUND",
            "message": "no project has the id 'p_deadbeef'",
            "details": [],
        }
    }


def test_delete_is_blocked_while_a_job_is_queued_or_running(data_dir: Path) -> None:
    project = _create_from_fixture()["project"]
    db_path = data_dir / "app.db"
    job = db.insert_job(db_path, kind="optimize", project_id=project["id"])
    project_dir = data_dir / "projects" / project["id"]

    # Freshly inserted rows are `queued`: that already blocks the delete.
    queued = client.delete(f"/projects/{project['id']}")
    assert queued.status_code == 409
    assert queued.json()["error"]["code"] == "JOB_RUNNING"
    assert job["id"] in queued.json()["error"]["message"]

    db.update_job(job["id"], db_path, status="running", progress=40)
    blocked = client.delete(f"/projects/{project['id']}")
    assert blocked.status_code == 409
    body = blocked.json()["error"]
    assert body["code"] == "JOB_RUNNING"
    assert job["id"] in body["message"]
    assert "wait for it to finish" in body["message"]
    assert body["details"] == [f"active job: {job['id']} (optimize, running)"]

    # Nothing was deleted while the job was active.
    assert client.get(f"/projects/{project['id']}").status_code == 200
    assert project_dir.is_dir()
    assert db.get_job(job["id"], db_path)["status"] == "running"

    # Once the job has failed, the project is deletable.
    db.update_job(job["id"], db_path, status="failed")
    deleted = client.delete(f"/projects/{project['id']}")
    assert deleted.status_code == 204
    assert not project_dir.exists()
    assert db.get_project(project["id"], db_path) is None
    assert db.get_job(job["id"], db_path) is None


def test_delete_keeps_the_shared_run_cache(data_dir: Path) -> None:
    # The cache is shared and content-hashed, so deleting a project leaves it
    # alone (docs/api.md, DELETE /projects/{id}).
    cache = data_dir / "cache.db"
    cache_bytes = b"SQLite format 3\x00 dummy cache standing in for the real one"
    cache.write_bytes(cache_bytes)

    project = _create_from_fixture()["project"]
    response = client.delete(f"/projects/{project['id']}")

    assert response.status_code == 204
    assert cache.is_file()
    assert cache.read_bytes() == cache_bytes
