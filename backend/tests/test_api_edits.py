"""Task 3.5: the five network-edit ops and the edits endpoints.

Every test creates its own project from the committed fixture OSM into a scratch
``ANDAR_DATA_DIR`` (the pattern from `test_api_projects.py`), so the tests never
touch the real ``data/`` folder and can assert exact versions: a fresh project
is version 1 with no ops, and every accepted POST bumps it by one.

The effects are always asserted through `GET /projects/{id}/network` — the same
response the editor draws — so a test proves the *rebuilt* network changed, not
just that the plain files were patched. The bogus-op test asserts the opposite:
the network payload is byte-identical before and after a rejected edit.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import projects as projects_api
from app.main import app

FIXTURE_OSM = Path(__file__).resolve().parent / "fixtures" / "crossing.osm.xml"

client = TestClient(app)


# --- Fixtures and helpers ---------------------------------------------------


@pytest.fixture()
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Scratch data root: the db and all project folders live here, not in data/."""
    monkeypatch.setenv(projects_api.DATA_DIR_ENV, str(tmp_path))
    return tmp_path


@pytest.fixture()
def project_id(data_dir: Path) -> str:
    """A freshly built fixture project, version 1, no edits."""
    with FIXTURE_OSM.open("rb") as handle:
        response = client.post(
            "/projects",
            data={"name": "Edit fixture"},
            files={"osm_file": ("crossing.osm.xml", handle, "application/xml")},
        )
    assert response.status_code == 201, response.text
    return response.json()["project"]["id"]


def _network(project_id: str) -> dict:
    """`GET /network` as JSON (the editor's view of the rebuilt network)."""
    response = client.get(f"/projects/{project_id}/network")
    assert response.status_code == 200, response.text
    return response.json()


def _edge(network: dict, edge_id: str) -> dict | None:
    """One edge payload by id (None when the rebuilt net no longer has it)."""
    return next(
        (edge for edge in network["edges"] if edge["id"] == edge_id), None
    )


def _junction(network: dict, junction_id: str) -> dict:
    return next(
        junction
        for junction in network["junctions"]
        if junction["id"] == junction_id
    )


def _turn_pairs(network: dict) -> set[tuple[str, str]]:
    return {(turn["from_edge"], turn["to_edge"]) for turn in network["turns"]}


def _apply(project_id: str, ops: list[dict]) -> dict:
    """POST a full ops list, assert it was accepted, and return the body."""
    response = client.post(
        f"/projects/{project_id}/network/edits", json={"ops": ops}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["valid"] is True
    assert body["errors"] == []
    return body


# --- One op at a time -------------------------------------------------------


def test_set_lane_count_changes_both_directions(project_id: str) -> None:
    baseline = _network(project_id)
    assert baseline["network_version"] == 1
    assert _edge(baseline, "201")["lane_count"] == 1
    assert _edge(baseline, "-201")["lane_count"] == 1

    body = _apply(
        project_id, [{"op": "set_lane_count", "edge_id": "201", "count": 2}]
    )
    assert body["network_version"] == 2
    # The response says the reverse twin was mirrored (module docstring).
    assert any("-201" in note for note in body["notes"])

    net = _network(project_id)
    assert net["network_version"] == 2
    assert _edge(net, "201")["lane_count"] == 2
    assert _edge(net, "-201")["lane_count"] == 2
    # Untouched arms stay at one lane.
    assert _edge(net, "202")["lane_count"] == 1


def test_set_speed_changes_kmh(project_id: str) -> None:
    baseline = _network(project_id)
    assert _edge(baseline, "202")["speed_kmh"] == pytest.approx(50.0, abs=0.01)

    body = _apply(
        project_id, [{"op": "set_speed", "edge_id": "202", "speed_kmh": 40}]
    )
    assert body["network_version"] == 2

    net = _network(project_id)
    assert _edge(net, "202")["speed_kmh"] == pytest.approx(40.0, abs=0.05)
    assert _edge(net, "-202")["speed_kmh"] == pytest.approx(40.0, abs=0.05)
    assert _edge(net, "201")["speed_kmh"] == pytest.approx(50.0, abs=0.01)


def test_toggle_one_way_removes_the_reverse_edge(project_id: str) -> None:
    baseline = _network(project_id)
    assert _edge(baseline, "-203") is not None
    assert _edge(baseline, "203")["one_way"] is False
    assert len(baseline["turns"]) == 12

    body = _apply(project_id, [{"op": "toggle_one_way", "edge_id": "203"}])
    assert body["network_version"] == 2
    assert any("-203" in note for note in body["notes"])

    net = _network(project_id)
    assert _edge(net, "203") is not None
    assert _edge(net, "-203") is None
    assert _edge(net, "203")["one_way"] is True
    # The movements onto the removed side are gone too (12 - 3 into -203).
    assert len(net["turns"]) == 9
    assert all(to_edge != "-203" for _, to_edge in _turn_pairs(net))


def test_set_turn_permission_bans_and_documents_re_allow(project_id: str) -> None:
    baseline = _network(project_id)
    # Fixture facts: 201 is the north approach; its left turn goes to -202 (east).
    assert ("201", "-202") in _turn_pairs(baseline)
    assert len(baseline["turns"]) == 12

    body = _apply(
        project_id,
        [
            {
                "op": "set_turn_permission",
                "from_edge": "201",
                "to_edge": "-202",
                "allowed": False,
            }
        ],
    )
    assert body["network_version"] == 2

    net = _network(project_id)
    assert len(net["turns"]) == 11
    assert ("201", "-202") not in _turn_pairs(net)
    # Neighbouring movements of the same approach survive.
    assert ("201", "-203") in _turn_pairs(net)

    # allowed=True is the documented no-op: send the full list without the ban
    # and the turn comes back from the base.
    restored = _apply(
        project_id,
        [
            {
                "op": "set_turn_permission",
                "from_edge": "201",
                "to_edge": "-202",
                "allowed": True,
            }
        ],
    )
    assert restored["network_version"] == 3
    assert any("no-op" in note for note in restored["notes"])
    assert len(_network(project_id)["turns"]) == 12


def test_set_junction_type_signalizes_the_junction(project_id: str) -> None:
    baseline = _network(project_id)
    assert _junction(baseline, "1")["type"] == "priority"

    body = _apply(
        project_id,
        [
            {
                "op": "set_junction_type",
                "junction_id": "1",
                "jtype": "traffic_light",
            }
        ],
    )
    assert body["network_version"] == 2
    assert any("traffic_light" in note for note in body["notes"])

    net = _network(project_id)
    assert _junction(net, "1")["type"] == "traffic_light"
    # Signalizing changes control, not the turn movements themselves.
    assert len(net["turns"]) == 12


# --- Failure keeps the previous network -------------------------------------


def test_bogus_edge_is_rejected_and_previous_network_is_kept(
    project_id: str,
) -> None:
    _apply(project_id, [{"op": "set_lane_count", "edge_id": "201", "count": 2}])
    before = _network(project_id)
    assert before["network_version"] == 2
    assert _edge(before, "201")["lane_count"] == 2

    response = client.post(
        f"/projects/{project_id}/network/edits",
        json={
            "ops": [
                {"op": "set_lane_count", "edge_id": "201", "count": 2},
                {"op": "set_speed", "edge_id": "nope", "speed_kmh": 40},
            ]
        },
    )
    assert response.status_code == 400
    body = response.json()
    assert body["valid"] is False
    assert len(body["errors"]) == 1
    error = body["errors"][0]
    assert error["code"] == "EDIT_FAILED"
    assert "op 2" in error["message"]
    assert "set_speed" in error["message"]
    assert "'nope' does not exist" in error["message"]

    # Nothing under net/ changed: same version, same geometry, same lane count.
    assert _network(project_id) == before

    # The stored ops list is still the last accepted one.
    stored = client.get(f"/projects/{project_id}/network/edits").json()
    assert stored == {
        "ops": [{"op": "set_lane_count", "edge_id": "201", "count": 2}],
        "network_version": 2,
    }


def test_empty_ops_resets_to_the_osm_base(project_id: str) -> None:
    _apply(
        project_id,
        [
            {"op": "set_lane_count", "edge_id": "201", "count": 2},
            {"op": "set_speed", "edge_id": "201", "speed_kmh": 40},
            {"op": "toggle_one_way", "edge_id": "203"},
            {
                "op": "set_turn_permission",
                "from_edge": "201",
                "to_edge": "-202",
                "allowed": False,
            },
            {
                "op": "set_junction_type",
                "junction_id": "1",
                "jtype": "traffic_light",
            },
        ],
    )
    edited = _network(project_id)
    assert edited["network_version"] == 2
    assert _edge(edited, "-203") is None

    body = _apply(project_id, [])
    assert body["network_version"] == 3
    assert body["notes"] == []

    reset = _network(project_id)
    assert reset["network_version"] == 3
    assert _edge(reset, "201")["lane_count"] == 1
    assert _edge(reset, "201")["speed_kmh"] == pytest.approx(50.0, abs=0.01)
    assert _edge(reset, "-203") is not None
    assert _edge(reset, "203")["one_way"] is False
    assert len(reset["turns"]) == 12
    assert ("201", "-202") in _turn_pairs(reset)
    assert _junction(reset, "1")["type"] == "priority"
    assert len(reset["edges"]) == 8


# --- Full list semantics ----------------------------------------------------


def test_multi_op_list_applies_in_order(project_id: str) -> None:
    ops = [
        {"op": "set_lane_count", "edge_id": "201", "count": 2},
        {"op": "set_speed", "edge_id": "201", "speed_kmh": 40},
        {"op": "set_junction_type", "junction_id": "1", "jtype": "traffic_light"},
    ]
    body = _apply(project_id, ops)
    assert body["network_version"] == 2
    # lane mirror note, speed mirror note, junction note — in that order.
    assert len(body["notes"]) == 3
    assert "lane" in body["notes"][0]
    assert "speed" in body["notes"][1]
    assert "traffic_light" in body["notes"][2]

    net = _network(project_id)
    assert net["network_version"] == 2
    assert _edge(net, "201")["lane_count"] == 2
    assert _edge(net, "201")["speed_kmh"] == pytest.approx(40.0, abs=0.05)
    assert _junction(net, "1")["type"] == "traffic_light"


def test_get_edits_reports_the_stored_list_and_version(project_id: str) -> None:
    initial = client.get(f"/projects/{project_id}/network/edits")
    assert initial.status_code == 200
    assert initial.json() == {"ops": [], "network_version": 1}

    ops = [
        {"op": "set_speed", "edge_id": "204", "speed_kmh": 30},
        {"op": "toggle_one_way", "edge_id": "203"},
    ]
    _apply(project_id, ops)
    stored = client.get(f"/projects/{project_id}/network/edits").json()
    assert stored == {"ops": ops, "network_version": 2}

    _apply(project_id, [])
    assert client.get(f"/projects/{project_id}/network/edits").json() == {
        "ops": [],
        "network_version": 3,
    }

    # Unknown project ids are the contract's 404 envelope, both methods.
    missing = client.get("/projects/p_deadbeef/network/edits")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"
    rejected = client.post(
        "/projects/p_deadbeef/network/edits", json={"ops": []}
    )
    assert rejected.status_code == 404
    assert rejected.json()["error"]["code"] == "NOT_FOUND"
