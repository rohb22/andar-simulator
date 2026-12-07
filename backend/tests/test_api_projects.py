"""Task 3.3: project create/list/detail, junction select and the Overpass guards.

The network build is the only slow part; every test works from the committed
fixture (`backend/tests/fixtures/crossing.osm.xml`), so **no Overpass call is
made anywhere** — the live bbox route is verified manually once in Phase 5, as
the task specifies.

Isolation: `ANDAR_DATA_DIR` is pointed at pytest's ``tmp_path`` for every test.
`app.api.projects.data_root()` reads the variable per call, so the SQLite file
and every project folder land in the temp dir — the real ``data/`` is never
touched (the last test asserts exactly that wiring).
"""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import projects as projects_api
from app.main import app

FIXTURE_OSM = Path(__file__).resolve().parent / "fixtures" / "crossing.osm.xml"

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
