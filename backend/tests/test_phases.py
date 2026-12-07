"""Task P.1: single-approach phase plans — defaults, validation and endpoints.

The default plan is verified against the committed 4-way fixture (junction
``"1"``: approach edges ``201`` N, ``202`` E, ``203`` S, ``204`` W, one L/T/R
movement each) and against the diagonal-arm fixture, whose north arm has no
compass label and must still get a phase (named ``Arm <edge>``).

The API tests build real projects from the fixtures with the same wiring as
`test_api_network.py` (``ANDAR_DATA_DIR`` points at pytest's ``tmp_path``), so
the real ``data/`` folder is never written.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.api import projects as projects_api
from app.main import app
from app.optimize.phases import (
    ApproachKeyError,
    Phase,
    PhaseValidationError,
    approach_key,
    default_phases,
    load_phases,
    phases_path,
    validate_phases,
)
from app.sim.network import load_net, turn_pairs

FIXTURE_OSM = Path(__file__).resolve().parent / "fixtures" / "crossing.osm.xml"

# The fixture's centre intersection and its four approach edges.
JUNCTION_ID = "1"
APPROACH_EDGES = {"N": "201", "E": "202", "S": "203", "W": "204"}
DEFAULT_NAMES = ["Northbound", "Eastbound", "Southbound", "Westbound"]

client = TestClient(app)


@pytest.fixture()
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Scratch data root: the db and all project folders live here, not in data/."""
    monkeypatch.setenv(projects_api.DATA_DIR_ENV, str(tmp_path))
    return tmp_path


def _create_project(name: str = "Phase fixture crossing") -> dict:
    """POST the fixture `.osm.xml` as multipart and return the project row."""
    with FIXTURE_OSM.open("rb") as handle:
        response = client.post(
            "/projects",
            data={"name": name},
            files={"osm_file": ("crossing.osm.xml", handle, "application/xml")},
        )
    assert response.status_code == 201, response.text
    return response.json()["project"]


def _project_with_net(data_dir: Path, net_path: Path) -> str:
    """A project row + folder whose `net.net.xml` is `net_path` (diagonal case)."""
    project = db.create_project(
        data_dir / "app.db", name="Diagonal phase crossing", source="osm_file"
    )
    db.update_project(
        project["id"],
        data_dir / "app.db",
        junction_id=JUNCTION_ID,
        status="network_ready",
    )
    target = data_dir / "projects" / project["id"] / "net" / "net.net.xml"
    target.parent.mkdir(parents=True)
    target.write_bytes(net_path.read_bytes())
    return project["id"]


def _net_of(data_dir: Path, project_id: str):
    return load_net(data_dir / "projects" / project_id / "net" / "net.net.xml")


def _get_phases(project_id: str) -> dict:
    response = client.get(f"/projects/{project_id}/phases")
    assert response.status_code == 200, response.text
    return response.json()


# --- Defaults ---------------------------------------------------------------


def test_fixture_default_is_four_single_approach_phases(fixture_net: Path) -> None:
    net = load_net(fixture_net)
    plan = default_phases(net, JUNCTION_ID)

    assert plan.source == "default"
    assert plan.unassigned == ()
    assert plan.warnings == ()
    assert [phase.id for phase in plan.phases] == ["p1", "p2", "p3", "p4"]
    assert [phase.name for phase in plan.phases] == DEFAULT_NAMES

    # Each phase is one approach, carrying exactly that approach's real turns.
    turn_by_movement = {
        (pair.from_edge_id, pair.to_edge_id): pair.turn
        for pair in turn_pairs(net, JUNCTION_ID)
    }
    for phase, label in zip(plan.phases, "NESW"):
        edge_id = APPROACH_EDGES[label]
        assert phase.from_edge == edge_id
        assert {movement[0] for movement in phase.movements} == {edge_id}
        assert {
            (movement[0], movement[1], turn_by_movement[movement])
            for movement in phase.movements
        } == {
            (pair.from_edge_id, pair.to_edge_id, pair.turn)
            for pair in turn_pairs(net, JUNCTION_ID)
            if pair.from_edge_id == edge_id
        }
        # One left, one through, one right — the fixture's real movement set.
        assert len(phase.movements) == 3


def test_default_endpoint_reports_the_default_plan(data_dir: Path) -> None:
    project = _create_project()
    body = _get_phases(project["id"])

    assert body["source"] == "default"
    assert body["unassigned"] == []
    assert body["warnings"] == []
    assert [phase["id"] for phase in body["phases"]] == ["p1", "p2", "p3", "p4"]
    assert [phase["name"] for phase in body["phases"]] == DEFAULT_NAMES
    for phase, label in zip(body["phases"], "NESW"):
        edge_id = APPROACH_EDGES[label]
        assert {movement[0] for movement in phase["movements"]} == {edge_id}
        assert len(phase["movements"]) == 3


def test_diagonal_arm_gets_its_own_arm_phase(
    data_dir: Path, diagonal_arm_net: Path
) -> None:
    project_id = _project_with_net(data_dir, diagonal_arm_net)
    body = _get_phases(project_id)

    names = [phase["name"] for phase in body["phases"]]
    # The diagonal arm (the fixture's north approach, edge 201) has no compass
    # label, so it is named by its edge id — but it is still a phase.
    assert "Arm 201" in names
    assert names == ["Eastbound", "Southbound", "Westbound", "Arm 201"]
    diagonal = next(phase for phase in body["phases"] if phase["name"] == "Arm 201")
    assert {movement[0] for movement in diagonal["movements"]} == {"201"}
    assert diagonal["movements"]
    assert all("201" in warning for warning in body["warnings"] if "compass label" in warning)


# --- POST roundtrip and validation -----------------------------------------


def test_post_roundtrip_stores_the_full_list(data_dir: Path) -> None:
    project = _create_project()
    default = _get_phases(project["id"])

    # Rename and reorder: the stored plan is exactly what the human posted.
    posted = [
        {"id": "p1", "name": "East leg", "movements": default["phases"][1]["movements"]},
        {"id": "p2", "name": "North leg", "movements": default["phases"][0]["movements"]},
    ]
    # Leave the other approaches' movements unassigned (reported, never green).
    response = client.post(f"/projects/{project['id']}/phases", json={"phases": posted})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source"] == "stored"
    assert body["phases"] == posted
    assert len(body["unassigned"]) == 6

    stored_path = phases_path(data_dir / "projects" / project["id"])
    assert stored_path.is_file()
    assert load_phases(stored_path) == [
        Phase(id="p1", name="East leg", movements=tuple(map(tuple, posted[0]["movements"]))),
        Phase(id="p2", name="North leg", movements=tuple(map(tuple, posted[1]["movements"]))),
    ]

    # GET now returns the stored plan, not the default.
    assert _get_phases(project["id"]) == body


def test_two_approaches_in_one_phase_is_400(data_dir: Path) -> None:
    project = _create_project()
    response = client.post(
        f"/projects/{project['id']}/phases",
        json={
            "phases": [
                {
                    "id": "p1",
                    "name": "Northbound",
                    "movements": [["201", "-202"], ["202", "-203"]],
                }
            ]
        },
    )

    assert response.status_code == 400, response.text
    error = response.json()["error"]
    assert error["code"] == "VALIDATION"
    assert error["message"] == (
        "a phase serves one approach — move 202 -> -203 to its own phase"
    )


def test_unknown_movement_is_400_listing_valid_ones(data_dir: Path) -> None:
    project = _create_project()
    response = client.post(
        f"/projects/{project['id']}/phases",
        json={
            "phases": [
                {"id": "p1", "name": "Northbound", "movements": [["999", "-999"]]}
            ]
        },
    )

    assert response.status_code == 400, response.text
    error = response.json()["error"]
    assert error["code"] == "VALIDATION"
    assert "movement 999 -> -999 does not exist" in error["message"]
    assert error["details"]
    valid_line = error["details"][0]
    assert valid_line.startswith("valid movements: ")
    assert "201 -> -202" in valid_line


def test_movements_left_out_are_reported_unassigned(data_dir: Path) -> None:
    project = _create_project()
    default = _get_phases(project["id"])

    # Drop exactly one real movement of the north approach.
    kept = [
        {
            "id": phase["id"],
            "name": phase["name"],
            "movements": [
                movement
                for movement in phase["movements"]
                if movement != ["201", "-204"]
            ],
        }
        for phase in default["phases"]
    ]
    response = client.post(f"/projects/{project['id']}/phases", json={"phases": kept})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["unassigned"] == [["201", "-204"]]
    # The approach still has a green for its through/left, so no "never green"
    # warning is needed here.
    assert body["warnings"] == []


def test_direct_validation_rejects_empty_and_duplicate_phases(fixture_net: Path) -> None:
    net = load_net(fixture_net)
    with pytest.raises(PhaseValidationError, match="phase plan is empty"):
        validate_phases(net, JUNCTION_ID, [])

    with pytest.raises(PhaseValidationError, match="has no movements"):
        validate_phases(net, JUNCTION_ID, [Phase(id="p1", name="Northbound", movements=())])

    duplicate = [
        Phase(id="p1", name="Northbound", movements=(("201", "-202"),)),
        Phase(id="p1", name="Eastbound", movements=(("202", "-203"),)),
    ]
    with pytest.raises(PhaseValidationError, match="used more than once"):
        validate_phases(net, JUNCTION_ID, duplicate)


# --- Approach keys ----------------------------------------------------------

def test_approach_key_accepts_labels_and_edge_keys(fixture_net: Path) -> None:
    net = load_net(fixture_net)

    assert approach_key(net, JUNCTION_ID, "N") == "201"
    assert approach_key(net, JUNCTION_ID, "edge:201") == "201"
    assert approach_key(net, JUNCTION_ID, "edge:204") == "204"
    # Diagonal/unlabelled arms are addressed the same way once they exist.
    assert approach_key(net, JUNCTION_ID, " edge:203 ") == "203"


def test_approach_key_rejects_unknown_ids_listing_valid_keys(
    fixture_net: Path,
) -> None:
    net = load_net(fixture_net)

    with pytest.raises(ApproachKeyError) as unknown_edge:
        approach_key(net, JUNCTION_ID, "edge:999")
    message = str(unknown_edge.value)
    assert "edge:999" in message
    assert "valid approach keys" in message
    assert "edge:201" in message and "N" in message

    with pytest.raises(ApproachKeyError) as unknown_label:
        approach_key(net, JUNCTION_ID, "Q")
    assert "valid approach keys" in str(unknown_label.value)
    assert "edge:202" in str(unknown_label.value)
