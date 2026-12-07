"""Task C.2: `GET`/`POST /projects/{id}/intersection` over the fixture network.

Every test builds a real project from `crossing.osm.xml` with the same wiring as
`test_api_demand.py` (``ANDAR_DATA_DIR`` -> pytest's `tmp_path`), so no Overpass
call is made and the real ``data/`` folder is never written. Junction ``"1"``
has the four approaches ``N, E, S, W`` (edges ``201..204``).
"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.api import projects as projects_api
from app.main import app
from app.sim.curation import default_intersection, load_intersection
from app.sim.network import load_net

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"
FIXTURE_OSM = FIXTURE_DIR / "crossing.osm.xml"
COUNTS_FULL = FIXTURE_DIR / "counts_full.csv"

client = TestClient(app)


@pytest.fixture()
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Scratch data root: the db and all project folders live here, not in data/."""
    monkeypatch.setenv(projects_api.DATA_DIR_ENV, str(tmp_path))
    return tmp_path


@pytest.fixture()
def project(data_dir: Path) -> dict:
    """A freshly built fixture project (junction ``"1"``, status network_ready)."""
    with FIXTURE_OSM.open("rb") as handle:
        response = client.post(
            "/projects",
            data={"name": "Fixture crossing"},
            files={"osm_file": ("crossing.osm.xml", handle, "application/xml")},
        )
    assert response.status_code == 201, response.text
    return response.json()["project"]


def _get(project_id: str) -> dict:
    response = client.get(f"/projects/{project_id}/intersection")
    assert response.status_code == 200, response.text
    return response.json()


def _post(project_id: str, document: dict):
    return client.post(f"/projects/{project_id}/intersection", json=document)


def _upload_counts(project_id: str, path: Path = COUNTS_FULL):
    return client.post(
        f"/projects/{project_id}/demand",
        files={
            "csv_file": (
                path.name,
                path.read_text(encoding="utf-8").encode("utf-8"),
                "text/csv",
            )
        },
    )


def _status(project_id: str) -> str:
    return client.get(f"/projects/{project_id}").json()["project"]["status"]


def _project_with_net(data_dir: Path, net_path: Path) -> str:
    """A project-like row + folder whose `net.net.xml` is `net_path`."""
    project = db.create_project(
        data_dir / "app.db", name="Diagonal crossing", source="osm_file"
    )
    db.update_project(
        project["id"],
        data_dir / "app.db",
        junction_id="1",
        status="network_ready",
    )
    target = data_dir / "projects" / project["id"] / "net" / "net.net.xml"
    target.parent.mkdir(parents=True)
    target.write_bytes(net_path.read_bytes())
    return project["id"]


# --- GET --------------------------------------------------------------------


def test_get_default_matches_the_curation_default(project: dict, data_dir: Path) -> None:
    body = _get(project["id"])

    net = load_net(projects_api._net_path(project["id"]))
    expected = default_intersection(net, center_junctions="1")
    assert body["intersection"] == expected.to_dict()
    assert body["warnings"] == []
    # GET has no `note` (only POST reports a demand clear).
    assert "note" not in body

    arms = {arm["edge"]: arm for arm in body["arms"]}
    assert arms["201"]["role"] == "entering"
    assert arms["201"]["from_label"] == "N"
    assert arms["201"]["lanes"] == 1
    assert arms["201"]["name"] is None
    assert arms["-201"]["role"] == "exiting"
    assert arms["-201"]["from_label"] == "N"


# --- POST -------------------------------------------------------------------


def test_post_roundtrip_stores_the_full_document(project: dict, data_dir: Path) -> None:
    default = _get(project["id"])
    document = json.loads(json.dumps(default["intersection"]))
    document["edges"]["201"]["name"] = "X Street"
    document["phase_order"] = ["202", "201"]

    response = _post(project["id"], document)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["note"] is None
    assert body["intersection"] == document
    assert body["warnings"] == []
    arms = {arm["edge"]: arm for arm in body["arms"]}
    assert arms["201"]["name"] == "X Street"

    stored = load_intersection(
        data_dir / "projects" / project["id"] / "net" / "intersection.json"
    )
    assert stored.to_dict() == document

    # GET returns the stored document, not the default.
    after = _get(project["id"])
    assert after["intersection"] == document
    assert after["arms"] == body["arms"]


def test_changed_arm_set_clears_demand_with_a_note(
    project: dict, data_dir: Path
) -> None:
    uploaded = _upload_counts(project["id"])
    assert uploaded.status_code == 200, uploaded.text
    assert _status(project["id"]) == "demand_ready"

    document = json.loads(json.dumps(_get(project["id"])["intersection"]))
    document["edges"]["204"]["role"] = "excluded"

    response = _post(project["id"], document)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["note"]
    assert "demand cleared" in body["note"]

    # Demand files are gone, the project is back to network_ready, and the
    # excluded arm is not an arm any more.
    demand_dir = data_dir / "projects" / project["id"] / "demand"
    assert not (demand_dir / "counts.csv").exists()
    assert not (demand_dir / "summary.json").exists()
    assert _status(project["id"]) == "network_ready"
    assert client.get(f"/projects/{project['id']}/demand").status_code == 404
    assert "204" not in {arm["edge"] for arm in body["arms"]}


def test_unchanged_save_keeps_demand_and_has_no_note(
    project: dict, data_dir: Path
) -> None:
    uploaded = _upload_counts(project["id"])
    assert uploaded.status_code == 200, uploaded.text
    summary = uploaded.json()["demand"]

    document = _get(project["id"])["intersection"]
    response = _post(project["id"], document)
    assert response.status_code == 200, response.text
    assert response.json()["note"] is None

    assert _status(project["id"]) == "demand_ready"
    stored = client.get(f"/projects/{project['id']}/demand")
    assert stored.status_code == 200
    assert stored.json()["demand"] == summary


def test_saved_curation_names_and_orders_the_default_phases(project: dict) -> None:
    """GET /phases derives from the stored curation (names, order, exclusion)."""
    document = json.loads(json.dumps(_get(project["id"])["intersection"]))
    document["edges"]["201"]["name"] = "X Street"
    document["edges"]["202"]["role"] = "excluded"
    document["phase_order"] = ["204"]
    assert _post(project["id"], document).status_code == 200

    phases = client.get(f"/projects/{project['id']}/phases").json()
    assert phases["source"] == "default"
    assert [phase["name"] for phase in phases["phases"]] == [
        "Westbound",
        "X Street",
        "Southbound",
    ]
    assert "202" not in {
        movement[0]
        for phase in phases["phases"]
        for movement in phase["movements"]
    }


# --- Diagonal arms and their warning ---------------------------------------


def test_diagonal_arm_warning_only_while_unnamed(
    data_dir: Path, diagonal_arm_net: Path
) -> None:
    """A named or excluded diagonal arm is a human answer, so it is silent."""
    project_id = _project_with_net(data_dir, diagonal_arm_net)

    unnamed = _get(project_id)
    assert unnamed["warnings"] == [
        "arm 201 has no compass label and no name — name it (or use 'edge:201' "
        "in your CSV) so demand and plans can refer to it."
    ]

    named = json.loads(json.dumps(unnamed["intersection"]))
    named["edges"]["201"]["name"] = "Soldiers Road"
    assert _post(project_id, named).json()["warnings"] == []

    excluded = json.loads(json.dumps(named))
    excluded["edges"]["201"]["role"] = "excluded"
    body = _post(project_id, excluded).json()
    assert body["warnings"] == []
    assert "201" not in {arm["edge"] for arm in body["arms"]}


# --- Validation and missing projects ---------------------------------------


def test_invalid_body_is_400_with_a_plain_message(project: dict) -> None:
    document = _get(project["id"])["intersection"]
    document["edges"]["201"]["role"] = "sideways"

    response = _post(project["id"], document)
    assert response.status_code == 400, response.text
    error = response.json()["error"]
    assert error["code"] == "VALIDATION"
    assert "unknown role 'sideways'" in error["message"]

    # Nothing was stored: GET still returns the default.
    assert _get(project["id"])["intersection"] == default_intersection(
        load_net(projects_api._net_path(project["id"])),
        center_junctions="1",
    ).to_dict()


def test_unknown_project_is_404() -> None:
    missing = "p_deadbeef"
    assert client.get(f"/projects/{missing}/intersection").status_code == 404
    response = _post(
        missing,
        {"center_junctions": ["1"], "edges": {}, "phase_order": []},
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"
