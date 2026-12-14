"""Task 3.6: `POST`/`GET /projects/{id}/demand` over the committed fixtures.

Every test builds a real project from `crossing.osm.xml` with the same wiring as
`test_api_projects.py` (multipart upload, `ANDAR_DATA_DIR` -> pytest's
`tmp_path`), so no Overpass call is made and the real ``data/`` is never
written. The fixture is a plain 4-way cross at junction ``"1"`` with the four
approaches ``N, E, S, W`` and one L/T/R movement each.

The three committed counts fixtures cover the whole contract:

* ``counts_full.csv`` — AGENTS.md §7 full schema, four periods, no assumptions.
* ``demand_simple_approach.csv`` — totals per approach, turn split and class mix
  assumed (labeled in `demand.assumptions`).
* ``demand_simple.csv`` — intersection totals, so the approach split is assumed
  as well.

Scratch CSVs (built here, never committed) cover the rejection paths: invalid
rows, and an unmapped approach label that only passes once `approach_map` is
supplied.
"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.api import projects as projects_api
from app.main import app

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"
FIXTURE_OSM = FIXTURE_DIR / "crossing.osm.xml"
COUNTS_FULL = FIXTURE_DIR / "counts_full.csv"
SIMPLE_APPROACH = FIXTURE_DIR / "demand_simple_approach.csv"
SIMPLE_INTERSECTION = FIXTURE_DIR / "demand_simple.csv"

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


def _upload(project_id: str, filename: str, content: str, **fields: str):
    """POST one counts file as multipart, with optional string form fields."""
    return client.post(
        f"/projects/{project_id}/demand",
        data=fields,
        files={"csv_file": (filename, content.encode("utf-8"), "text/csv")},
    )


def _upload_fixture(project_id: str, path: Path, **fields: str):
    """POST one of the committed counts fixtures."""
    return _upload(project_id, path.name, path.read_text(encoding="utf-8"), **fields)


def _status(project_id: str) -> str:
    """The project's stored status, read back through the API."""
    return client.get(f"/projects/{project_id}").json()["project"]["status"]


# --- Full schema ------------------------------------------------------------


def test_full_counts_upload_is_complete_and_needs_no_assumptions(
    project: dict, data_dir: Path
) -> None:
    response = _upload_fixture(project["id"], COUNTS_FULL)
    assert response.status_code == 200, response.text

    demand = response.json()["demand"]
    assert demand["valid"] is True
    assert demand["errors"] == []
    assert demand["format"] == "full"
    assert demand["intersection_id"] == "fixture-crossing"
    assert demand["classes_present"] == ["car", "motorcycle"]
    # Full data has every dimension; nothing may be inferred (AGENTS §7).
    assert demand["assumptions"] == []
    assert demand["notes"] == []

    # counts_full.csv covers 07-09, 12-14, 17-19 and 22-24, so all four
    # configured periods are complete — nothing is a "no_data" gap.
    assert [period["id"] for period in demand["periods"]] == [
        "am_peak",
        "midday",
        "pm_peak",
        "night",
    ]
    assert all(period["status"] == "complete" for period in demand["periods"])
    assert sum(period["total_vehicles"] for period in demand["periods"]) == (
        1680 + 1008 + 2016 + 336
    )
    # 840 veh/h in each of the two AM bins, averaged over two covered hours.
    am_peak = demand["periods"][0]
    assert am_peak["window"] == "07:00-09:00"
    assert am_peak["covered_minutes"] == 120
    assert am_peak["assumed_zero"] == []

    # The upload really landed and the project may now run the optimizer.
    assert _status(project["id"]) == "demand_ready"
    project_dir = data_dir / "projects" / project["id"] / "demand"
    assert (project_dir / "counts.csv").is_file()
    assert (project_dir / "counts.json").is_file()
    assert (project_dir / "upload_meta.json").is_file()
    assert (project_dir / "summary.json").is_file()


# --- Simple schemas ---------------------------------------------------------


def test_simple_approach_upload_labels_turn_split_and_class_assumption(
    project: dict,
) -> None:
    response = _upload_fixture(project["id"], SIMPLE_APPROACH)
    assert response.status_code == 200, response.text

    demand = response.json()["demand"]
    assert demand["format"] == "simple_approach"
    assert demand["classes_present"] == ["car"]
    assert demand["intersection_id"] is None  # the schema carries no id

    kinds = [assumption["kind"] for assumption in demand["assumptions"]]
    assert kinds == ["turn_split", "class_all_car"]
    turn_split = demand["assumptions"][0]
    assert turn_split["editable"] is True
    assert turn_split["values"] == {"T": 0.7, "R": 0.15, "L": 0.15}
    assert "car" in demand["assumptions"][1]["detail"]

    # Only 07-08 and 17-18 are counted: midday and night must stay no_data
    # instead of being filled with invented demand (AGENTS §7).
    statuses = {
        period["id"]: (period["status"], period["total_vehicles"])
        for period in demand["periods"]
    }
    assert statuses["am_peak"] == ("complete", 300 + 280 + 220 + 220)
    assert statuses["pm_peak"] == ("complete", 360 + 340 + 260 + 260)
    assert statuses["midday"][0] == "no_data"
    assert statuses["night"][0] == "no_data"
    assert _status(project["id"]) == "demand_ready"


def test_simple_intersection_upload_adds_the_approach_split_assumption(
    project: dict,
) -> None:
    response = _upload_fixture(project["id"], SIMPLE_INTERSECTION)
    assert response.status_code == 200, response.text

    demand = response.json()["demand"]
    assert demand["format"] == "simple_intersection"
    kinds = [assumption["kind"] for assumption in demand["assumptions"]]
    # Totals with no approach column: split across the junction's four arms.
    assert "approach_split" in kinds
    assert kinds == ["approach_split", "turn_split", "class_all_car"]
    assert demand["assumptions"][0]["editable"] is False

    periods = {period["id"]: period for period in demand["periods"]}
    assert periods["am_peak"]["total_vehicles"] == 600
    assert periods["midday"]["total_vehicles"] == 360
    assert periods["pm_peak"]["total_vehicles"] == 720
    # The single 22:00-23:00 bin still makes the wrapping night period usable.
    assert periods["night"]["status"] == "complete"
    assert periods["night"]["total_vehicles"] == 60


# --- Rejections -------------------------------------------------------------


# One broken full-schema file hitting four different row checks. Row numbers
# are physical lines: header = 1.
BROKEN_CSV = """\
intersection_id,approach,turn,time_start,time_end,vehicle_class,count
fixture-crossing,N,X,07:00,08:00,car,100
fixture-crossing,N,T,25:00,08:00,car,-5
fixture-crossing,N,T,07:00,08:00,spaceship,10
"""


def test_broken_csv_returns_every_row_error_and_keeps_prior_demand(
    project: dict,
) -> None:
    rejected = _upload(project["id"], "broken.csv", BROKEN_CSV)
    assert rejected.status_code == 400, rejected.text
    body = rejected.json()
    assert body["valid"] is False
    assert [(error["code"], error["row"]) for error in body["errors"]] == [
        ("CSV_BAD_TURN", 2),
        ("CSV_BAD_TIME", 3),
        ("CSV_BAD_COUNT", 3),
        ("CSV_UNKNOWN_CLASS", 4),
    ]
    assert all(error["message"] for error in body["errors"])
    # A rejected upload must not make the project demand-ready, and nothing is
    # readable as demand yet.
    assert _status(project["id"]) == "network_ready"
    assert client.get(f"/projects/{project['id']}/demand").status_code == 404

    # A valid upload, then a broken one: the stored demand must survive.
    valid = _upload_fixture(project["id"], COUNTS_FULL)
    assert valid.status_code == 200, valid.text
    stored = valid.json()["demand"]

    again = _upload(project["id"], "broken.csv", BROKEN_CSV)
    assert again.status_code == 400
    assert again.json()["valid"] is False

    after = client.get(f"/projects/{project['id']}/demand")
    assert after.status_code == 200
    assert after.json()["demand"] == stored
    assert _status(project["id"]) == "demand_ready"


NE_CSV = """\
time_start,time_end,approach,count
07:00,08:00,NE,300
"""


def test_unmapped_approach_is_rejected_with_valid_labels_then_mapped(
    project: dict,
) -> None:
    rejected = _upload(project["id"], "northeast.csv", NE_CSV)
    assert rejected.status_code == 400, rejected.text
    error = rejected.json()["error"]
    assert error["code"] == "VALIDATION"
    # The flow-builder message names the offending label and the mapping hint.
    assert "'NE'" in error["message"]
    assert "N, E, S, W" in error["message"]
    assert "approach mapping" in error["message"].lower()
    assert _status(project["id"]) != "demand_ready"
    # A rejected upload publishes nothing at all.
    assert client.get(f"/projects/{project['id']}/demand").status_code == 404

    accepted = _upload(
        project["id"],
        "northeast.csv",
        NE_CSV,
        approach_map=json.dumps({"NE": "N"}),
    )
    assert accepted.status_code == 200, accepted.text
    demand = accepted.json()["demand"]
    assert demand["format"] == "simple_approach"
    am_peak = next(period for period in demand["periods"] if period["id"] == "am_peak")
    assert am_peak["status"] == "complete"
    assert am_peak["total_vehicles"] == 300
    assert _status(project["id"]) == "demand_ready"


# --- Diagonal arms (addendum D.1 / curation N9) ------------------------------


def test_diagonal_arm_is_addressable_by_its_edge_key(
    data_dir: Path, diagonal_arm_net: Path
) -> None:
    """A diagonal arm has no compass label but is still a curated demand arm.

    Curation replaces the old "diagonal arms are never guessed" refusal: the
    arm's token is ``edge:<id>`` until a human names it, and a simple total is
    split across the kept entering arms exactly as before.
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
    net_path = data_dir / "projects" / project["id"] / "net" / "net.net.xml"
    net_path.parent.mkdir(parents=True)
    net_path.write_bytes(diagonal_arm_net.read_bytes())

    response = _upload_fixture(project["id"], SIMPLE_INTERSECTION)
    assert response.status_code == 200, response.text
    demand = response.json()["demand"]
    assert all(period["status"] == "complete" for period in demand["periods"])
    assert _status(project["id"]) == "demand_ready"

    # The diagonal arm (the fixture's north approach, edge 201) is addressed by
    # its explicit edge key; no compass label is invented for it.
    edge_csv = """\
time_start,time_end,approach,count
07:00,08:00,edge:201,300
"""
    accepted = _upload(project["id"], "diagonal.csv", edge_csv)
    assert accepted.status_code == 200, accepted.text
    am_peak = next(
        period
        for period in accepted.json()["demand"]["periods"]
        if period["id"] == "am_peak"
    )
    assert am_peak["status"] == "complete"
    assert am_peak["total_vehicles"] == 300


# --- T-junctions (addendum T.1) ---------------------------------------------


T_JUNCTION_OSM = FIXTURE_DIR / "t_junction.osm.xml"


def test_t_junction_upload_succeeds_with_the_adjusted_split(data_dir: Path) -> None:
    """The T fixture accepts simple counts and reports the restricted split."""
    with T_JUNCTION_OSM.open("rb") as handle:
        created = client.post(
            "/projects",
            data={"name": "Fixture T-junction"},
            files={"osm_file": ("t_junction.osm.xml", handle, "application/xml")},
        )
    assert created.status_code == 201, created.text
    project = created.json()["project"]
    assert project["junction_id"] == "1"

    # demand_simple.csv totals work here exactly as on a cross: 300 in the AM
    # bin, split 100 per approach, then over the movements that exist. Before
    # T.1 the stem's 70% through share made the flow dry-run reject the upload.
    response = _upload_fixture(project["id"], SIMPLE_INTERSECTION)
    assert response.status_code == 200, response.text

    demand = response.json()["demand"]
    assert demand["format"] == "simple_intersection"
    kinds = [assumption["kind"] for assumption in demand["assumptions"]]
    assert kinds == [
        "approach_split",
        "turn_split",
        "turn_split_adjusted",
        "class_all_car",
    ]
    adjusted = demand["assumptions"][2]
    assert adjusted["editable"] is False
    assert set(adjusted["values"]) == {"N", "E", "W"}
    assert adjusted["values"]["N"] == {"L": 0.5, "R": 0.5}
    assert "N has no T movement" in adjusted["detail"]
    # The editable, uniform split is still there for the page's inputs.
    assert demand["assumptions"][1]["values"] == {"T": 0.7, "R": 0.15, "L": 0.15}

    # Demand totals are unchanged by the restriction (nothing created/destroyed).
    periods = {period["id"]: period for period in demand["periods"]}
    assert periods["am_peak"]["status"] == "complete"
    assert periods["am_peak"]["total_vehicles"] == 600
    assert periods["pm_peak"]["total_vehicles"] == 720
    assert _status(project["id"]) == "demand_ready"

    # GET echoes the same summary, adjusted assumption included.
    stored = client.get(f"/projects/{project['id']}/demand")
    assert stored.status_code == 200
    assert stored.json()["demand"] == demand


def test_vph_summary_reports_converted_vehicles_not_the_raw_rates(
    project: dict, data_dir: Path
) -> None:
    """600 veh/h over four 30-minute bins is 1,200 vehicles, not 2,400."""
    content = (
        "time_start,time_end,approach,count\n"
        "07:00,07:30,N,600\n"
        "07:30,08:00,N,600\n"
        "08:00,08:30,N,600\n"
        "08:30,09:00,N,600\n"
    )
    response = _upload(project["id"], "vph.csv", content, counts_unit="vph")
    assert response.status_code == 200, response.text

    demand = response.json()["demand"]
    assert demand["assumptions"][0]["kind"] == "counts_unit"
    periods = {period["id"]: period for period in demand["periods"]}
    assert periods["am_peak"]["status"] == "complete"
    assert periods["am_peak"]["covered_minutes"] == 120
    assert periods["am_peak"]["total_vehicles"] == 1200
    assert _status(project["id"]) == "demand_ready"


# --- Curated arm names (addendum curation, Task C.2) ------------------------


def _save_curation(project_id: str, updates: dict[str, dict], **document) -> dict:
    """POST the default curation with per-edge updates; return the response body."""
    default = client.get(f"/projects/{project_id}/intersection").json()
    body = json.loads(json.dumps(default["intersection"]))
    for edge_id, entry in updates.items():
        body["edges"][edge_id].update(entry)
    body.update(document)
    response = client.post(f"/projects/{project_id}/intersection", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_demand_approach_can_be_an_arm_name(project: dict) -> None:
    _save_curation(project["id"], {"201": {"name": "North Street"}})

    named_csv = """\
time_start,time_end,approach,count
07:00,08:00,north street,300
"""
    response = _upload(project["id"], "named.csv", named_csv)
    assert response.status_code == 200, response.text

    demand = response.json()["demand"]
    assert demand["format"] == "simple_approach"
    am_peak = next(period for period in demand["periods"] if period["id"] == "am_peak")
    assert am_peak["status"] == "complete"
    assert am_peak["total_vehicles"] == 300
    # The resolution is reported, never silent (the CSV used lower case).
    assert any("North Street" in note for note in demand["notes"])
    assert _status(project["id"]) == "demand_ready"


def test_demand_on_an_excluded_arm_is_400_listing_valid_names(project: dict) -> None:
    _save_curation(
        project["id"],
        {
            "201": {"name": "North Street"},
            "202": {"name": "Service Road", "role": "excluded"},
            "203": {"name": "South Street"},
            "204": {"name": "West Street"},
        },
    )

    excluded_csv = """\
time_start,time_end,approach,count
07:00,08:00,edge:202,300
"""
    response = _upload(project["id"], "excluded.csv", excluded_csv)
    assert response.status_code == 400, response.text
    error = response.json()["error"]
    assert error["code"] == "VALIDATION"
    assert "'edge:202'" in error["message"]
    # Valid arm names are listed; the excluded arm is not offered.
    assert "North Street" in error["message"]
    assert "South Street" in error["message"]
    assert "West Street" in error["message"]
    assert "Service Road" not in error["message"]
    assert _status(project["id"]) == "network_ready"


# --- Read-back --------------------------------------------------------------


def test_get_demand_returns_the_stored_summary_and_approach_map(
    project: dict,
) -> None:
    empty = client.get(f"/projects/{project['id']}/demand")
    assert empty.status_code == 404
    assert empty.json()["error"]["code"] == "NOT_FOUND"
    assert empty.json()["error"]["message"] == "no demand uploaded yet"

    mapping = {"NE": "N"}  # unused by full counts; still the user's choice
    uploaded = _upload_fixture(
        project["id"], COUNTS_FULL, approach_map=json.dumps(mapping)
    )
    assert uploaded.status_code == 200, uploaded.text
    expected = uploaded.json()["demand"]

    stored = client.get(f"/projects/{project['id']}/demand")
    assert stored.status_code == 200
    assert stored.json() == {"demand": expected, "approach_map": mapping}


def test_demand_endpoints_404_for_an_unknown_project() -> None:
    missing = "p_deadbeef"
    post = _upload(missing, "counts.csv", COUNTS_FULL.read_text(encoding="utf-8"))
    assert post.status_code == 404
    assert post.json()["error"]["code"] == "NOT_FOUND"

    get = client.get(f"/projects/{missing}/demand")
    assert get.status_code == 404
    assert get.json()["error"]["code"] == "NOT_FOUND"


# --- Preconditions and form fields ------------------------------------------


def test_upload_before_a_network_exists_is_a_409_precondition(data_dir: Path) -> None:
    # A row with no folder and no net: the endpoint must refuse with the
    # contract's PRECONDITION code rather than a 500.
    project = db.create_project(
        data_dir / "app.db", name="No network", source="osm_file"
    )
    response = _upload_fixture(project["id"], COUNTS_FULL)
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "PRECONDITION"
    assert error["message"] == "network not built yet — create the project first"


def test_bad_form_json_is_a_validation_error(project: dict) -> None:
    response = _upload_fixture(
        project["id"], COUNTS_FULL, approach_map="{not json"
    )
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "VALIDATION"
    assert any("approach_map" in detail for detail in error["details"])

    unit = _upload_fixture(project["id"], COUNTS_FULL, counts_unit="mph")
    assert unit.status_code == 400
    assert unit.json()["error"]["code"] == "VALIDATION"
    assert any("counts_unit" in detail for detail in unit.json()["error"]["details"])
