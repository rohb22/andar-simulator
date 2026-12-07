"""Task 3.4: `GET /projects/{id}/network` geometry, labels, turns and version.

Each test builds a real project from the committed fixture OSM using the same
wiring as `test_api_projects.py` — multipart upload, `ANDAR_DATA_DIR` pointed at
pytest's `tmp_path` — so no Overpass call is made and the real ``data/`` is
never written.

Ground truth used below: `crossing.osm.xml` is a plain 4-way cross centred on
lat 14.40930 / lon 121.04750 with ~200 m arms and no ``oneway`` tags, so
netconvert produces junction ``"1"`` (priority), four approach edges, four exit
edges, one lane each, all two-way.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.api import network as network_api
from app.api import projects as projects_api
from app.main import app
from app.sim.curation import (
    default_intersection,
    intersection_path,
    save_intersection,
)
from app.sim.network import load_net

FIXTURE_OSM = Path(__file__).resolve().parent / "fixtures" / "crossing.osm.xml"

# The fixture's centre intersection, from the committed OSM fixture.
JUNCTION_LON = 121.04750
JUNCTION_LAT = 14.40930
# The fixture arms are ~200 m long, so every point stays in this small box.
LON_RANGE = (121.04540, 121.04960)
LAT_RANGE = (14.40740, 14.41120)

client = TestClient(app)


@pytest.fixture()
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Scratch data root: the db and all project folders live here, not in data/."""
    monkeypatch.setenv(projects_api.DATA_DIR_ENV, str(tmp_path))
    return tmp_path


def _create_project(name: str = "Fixture crossing") -> dict:
    """POST the fixture `.osm.xml` as multipart and return the project row."""
    with FIXTURE_OSM.open("rb") as handle:
        response = client.post(
            "/projects",
            data={"name": name},
            files={"osm_file": ("crossing.osm.xml", handle, "application/xml")},
        )
    assert response.status_code == 201, response.text
    return response.json()["project"]


def _network(project_id: str) -> dict:
    """GET the network payload, asserting the 200 contract path."""
    response = client.get(f"/projects/{project_id}/network")
    assert response.status_code == 200, response.text
    return response.json()


def _in_box(lon: float, lat: float) -> bool:
    return LON_RANGE[0] <= lon <= LON_RANGE[1] and LAT_RANGE[0] <= lat <= LAT_RANGE[1]


def _project_with_net(data_dir: Path, net_path: Path) -> str:
    """A project-like row + folder whose `net.net.xml` is `net_path`.

    The committed fixture's four arms are clean; the diagonal-arm case needs a
    rebuilt net instead, so the row and the net file are wired by hand (same
    layout `POST /projects` writes).
    """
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


# --- Geometry ---------------------------------------------------------------


def test_network_geometry_matches_the_contract(data_dir: Path) -> None:
    project = _create_project()
    body = _network(project["id"])

    assert body["junction_id"] == "1"
    # No edits yet, so the network is still the first version (Task 3.5 bumps it).
    assert body["network_version"] == 1
    # A clean four-arm cross has nothing to warn about (addendum D.1).
    assert body["warnings"] == []

    # --- junctions: the target plus its four dead ends, in map coordinates.
    junctions = {junction["id"]: junction for junction in body["junctions"]}
    assert {"1", "101", "102", "103", "104"} <= set(junctions)
    assert all(
        set(junction) == {"id", "type", "lon", "lat"}
        for junction in junctions.values()
    )
    assert junctions["1"]["type"] == "priority"
    assert junctions["1"]["lon"] == pytest.approx(JUNCTION_LON, abs=1e-4)
    assert junctions["1"]["lat"] == pytest.approx(JUNCTION_LAT, abs=1e-4)
    for junction in body["junctions"]:
        assert _in_box(junction["lon"], junction["lat"]), junction

    # --- edges: eight real roads, everything else derived from the contract.
    edges = body["edges"]
    assert len(edges) == 8
    assert not any(edge["id"].startswith(":") for edge in edges)
    edge_ids = {edge["id"] for edge in edges}
    assert all(edge["from_junction"] in junctions for edge in edges)
    assert all(edge["to_junction"] in junctions for edge in edges)

    # Every fixture edge touches junction "1", so every edge carries a label and
    # the response has exactly the contract's keys (no extra fields).
    for edge in edges:
        assert set(edge) == {
            "id",
            "from_junction",
            "to_junction",
            "name",
            "lane_count",
            "speed_kmh",
            "one_way",
            "label",
            "shape",
            "lanes",
        }, edge

        assert edge["label"] in {"N", "E", "S", "W"}
        assert edge["lane_count"] == 1
        # The fixture is 50 km/h residential: 13.89 m/s * 3.6.
        assert edge["speed_kmh"] == pytest.approx(13.89 * 3.6, abs=0.1)
        # Each arm has a reverse twin, so nothing is one-way in this network.
        assert edge["one_way"] is False, edge

        assert len(edge["shape"]) >= 2
        for point in edge["shape"]:
            assert isinstance(point, list) and len(point) == 2
            lon, lat = point
            assert isinstance(lon, float) and isinstance(lat, float)
            assert _in_box(lon, lat), point

        assert len(edge["lanes"]) == edge["lane_count"]
        for lane in edge["lanes"]:
            assert set(lane) == {"index", "speed_kmh", "allows"}
            assert lane["index"] == 0
            assert lane["speed_kmh"] == pytest.approx(edge["speed_kmh"])
            # A lane with no allowed class could not be driven at all.
            assert lane["allows"], edge["id"]
            assert set(lane["allows"]) <= set(network_api.REPORTED_VCLASSES)
            assert "passenger" in lane["allows"]

    # --- labels: four approaches and four exits, one per compass side.
    approaches = [edge for edge in edges if edge["to_junction"] == "1"]
    exits = [edge for edge in edges if edge["from_junction"] == "1"]
    assert len(approaches) == 4 and len(exits) == 4
    assert {edge["label"] for edge in approaches} == {"N", "E", "S", "W"}
    assert {edge["label"] for edge in exits} == {"N", "E", "S", "W"}

    # --- turns: one L, one T and one R per approach (Phase-1 `turn_pairs`).
    turns = body["turns"]
    assert len(turns) == 12
    for turn in turns:
        assert set(turn) == {"from_edge", "to_edge", "turn", "from_label", "to_label"}
        assert turn["turn"] in {"L", "T", "R"}
        assert turn["from_edge"] in edge_ids and turn["to_edge"] in edge_ids

    by_movement = {
        (turn["from_label"], turn["to_label"]): turn["turn"] for turn in turns
    }
    # North-approach traffic travels southbound: east is the driver's left.
    assert by_movement[("N", "E")] == "L"
    assert by_movement[("N", "S")] == "T"
    assert by_movement[("N", "W")] == "R"
    for label in "NESW":
        assert sorted(
            turn["turn"] for turn in turns if turn["from_label"] == label
        ) == ["L", "R", "T"]


# --- Label rule -------------------------------------------------------------


def test_labels_stay_on_edges_touching_the_selected_junction(data_dir: Path) -> None:
    # A dead-end junction (one arm in, one out) proves the "touching only" rule:
    # the six arms on the far side of the crossing must lose their label.
    project = _create_project()
    net = load_net(data_dir / "projects" / project["id"] / "net" / "net.net.xml")

    payload = network_api.build_network(net, "101", 1)

    assert payload.junction_id == "101"
    assert len(payload.edges) == 8
    labeled = {edge.id for edge in payload.edges if edge.label is not None}
    touching = {
        edge.id
        for edge in payload.edges
        if edge.from_junction == "101" or edge.to_junction == "101"
    }
    # Labels never leak outside the selected junction.
    assert labeled <= touching
    # Junction "101" has no movements, so only its approach is labelled: exit
    # labels are carried by movements (a project target always has some).
    assert labeled == {"-201"}
    assert len(touching) == 2

    # The endpoint serialises with `exclude_none`, so those edges lose the key
    # entirely instead of carrying `"label": null`.
    serialized = payload.model_dump(exclude_none=True)
    elsewhere = [edge for edge in serialized["edges"] if edge["id"] not in touching]
    assert elsewhere
    assert all("label" not in edge for edge in elsewhere)


# --- Diagonal arms (addendum D.1) -------------------------------------------


def test_diagonal_arm_renders_unlabelled_with_a_warning(
    data_dir: Path, diagonal_arm_net: Path
) -> None:
    project_id = _project_with_net(data_dir, diagonal_arm_net)
    body = _network(project_id)

    # The endpoint renders instead of 500-ing, and says why an arm is bare.
    assert body["junction_id"] == "1"
    assert body["network_version"] == 1
    assert body["warnings"]
    assert any(
        "bearing" in warning
        and "not within a cardinal compass window" in warning
        and "diagonal" in warning
        for warning in body["warnings"]
    ), body["warnings"]

    # The three remaining arms keep their compass labels; the diagonal arm (the
    # fixture's north arm, edge 201, moved to a ~30.6-degree bearing) is drawn
    # but unlabelled, so `exclude_none` drops its `label` key.
    approaches = [edge for edge in body["edges"] if edge["to_junction"] == "1"]
    labelled = {
        edge["label"] for edge in approaches if edge.get("label") is not None
    }
    assert labelled == {"E", "S", "W"}

    diagonal = next(edge for edge in approaches if edge["id"] == "201")
    assert "label" not in diagonal
    assert len(diagonal["shape"]) >= 2
    diagonal_exit = next(edge for edge in body["edges"] if edge["id"] == "-201")
    assert "label" not in diagonal_exit

    # Movements through the unlabelled arm are omitted, not guessed at.
    assert body["turns"]
    assert all(
        turn["from_edge"] != "201" and turn["to_edge"] != "-201"
        for turn in body["turns"]
    )
    assert all(
        turn["from_label"] in {"N", "E", "S", "W"}
        and turn["to_label"] in {"N", "E", "S", "W"}
        for turn in body["turns"]
    )


# --- Stored curation silences the raw geometry notes ------------------------


def test_stored_curation_silences_the_diagonal_warnings(
    data_dir: Path, diagonal_arm_net: Path
) -> None:
    project_id = _project_with_net(data_dir, diagonal_arm_net)

    # No curation yet: the raw bearing note is reported, unchanged.
    before = _network(project_id)
    assert any("compass window" in warning for warning in before["warnings"])

    net = load_net(data_dir / "projects" / project_id / "net" / "net.net.xml")
    project_dir = data_dir / "projects" / project_id
    save_intersection(
        intersection_path(project_dir),
        default_intersection(net, center_junctions="1"),
    )

    after = _network(project_id)
    # Only the notes a curation answers are dropped; everything else stays.
    assert not [
        warning
        for warning in after["warnings"]
        if "compass window" in warning or "U-turn" in warning
    ]
    # Filtering warnings changes no geometry or movements.
    assert after["turns"] == before["turns"]
    assert [edge["id"] for edge in after["edges"]] == [
        edge["id"] for edge in before["edges"]
    ]


def test_curation_filter_keeps_unrelated_warnings() -> None:
    warnings = [
        "bearing 30.6 degrees is not within a cardinal compass window; ...",
        "edge '201' -> '-201' is a U-turn ...",
        "unsafe green for phase 2 ...",
    ]
    assert network_api._warnings_after_curation(warnings, curated=True) == [
        "unsafe green for phase 2 ..."
    ]
    assert network_api._warnings_after_curation(warnings, curated=False) == warnings


# --- Errors -----------------------------------------------------------------


def test_unknown_project_and_missing_network_are_404_envelopes(data_dir: Path) -> None:
    missing = client.get("/projects/p_deadbeef/network")
    assert missing.status_code == 404
    assert missing.json() == {
        "error": {
            "code": "NOT_FOUND",
            "message": "no project has the id 'p_deadbeef'",
            "details": [],
        }
    }

    # A known project whose net file is gone is a 404 too: the contract lists
    # no other error for this endpoint, and the message says what is missing.
    project = _create_project()
    (data_dir / "projects" / project["id"] / "net" / "net.net.xml").unlink()

    gone = client.get(f"/projects/{project['id']}/network")
    assert gone.status_code == 404
    assert gone.json()["error"]["code"] == "NOT_FOUND"
    assert "no built network" in gone.json()["error"]["message"]
