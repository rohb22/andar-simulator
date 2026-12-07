"""Tests for the demand CSV -> flows conversion on the fixture crossing."""

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from app.demand.flows import FlowBuildError, build_flows, load_rows_naive
from app.sim.network import load_net, turn_pairs
from app.vehicle_params import VEHICLE_TYPES

# Junction id recorded in Task 1.2 for backend/tests/fixtures/crossing.osm.xml.
JUNCTION_ID = "1"
SAMPLE_CSV = Path(__file__).resolve().parent / "fixtures" / "demand_sample.csv"
# 07:00 -> 08:00 is the single time bin of the sample file.
TIME_START_S = 7 * 60 * 60
TIME_END_S = 8 * 60 * 60


@pytest.fixture(scope="session")
def net(fixture_net):
    """Load the session fixture net once; the net itself is built only once."""
    return load_net(fixture_net)


@pytest.fixture()
def built(net, tmp_path):
    """Rows from the committed sample CSV, and the routes file built from them."""
    rows = load_rows_naive(SAMPLE_CSV)
    out_path = build_flows(net, JUNCTION_ID, rows, tmp_path / "flows.xml")
    return rows, ET.parse(out_path).getroot(), out_path


def test_one_flow_per_counted_group(built):
    rows, root, out_path = built

    # load_rows_naive: "07:00" / "08:00" become seconds since midnight and
    # `count` becomes an int.
    assert len(rows) == 16
    assert (rows[0]["time_start"], rows[0]["time_end"]) == (TIME_START_S, TIME_END_S)
    assert rows[0]["count"] == 150
    assert all(isinstance(row["count"], int) for row in rows)

    assert out_path.exists()
    assert root.tag == "routes"

    flows = root.findall("flow")
    assert len(flows) == 16  # one per counted (approach, turn, class) group
    ids = [flow.get("id") for flow in flows]
    assert len(ids) == len(set(ids))

    # A 07:00-08:00 count is itself the hourly rate when the flow covers
    # 0..3600 s, so `number` equals `count`.
    for flow in flows:
        approach, turn, class_id = flow.get("id").removeprefix("f_").split("_")
        expected = next(
            row["count"]
            for row in rows
            if (row["approach"], row["turn"], row["vehicle_class"])
            == (approach, turn, class_id)
        )
        assert flow.get("number") == str(expected)
        assert (flow.get("begin"), flow.get("end")) == ("0", "3600")

    by_id = {flow.get("id"): flow for flow in flows}
    assert by_id["f_N_T_car"].get("number") == "150"
    assert by_id["f_N_T_motorcycle"].get("number") == "50"


def test_routes_are_real_turn_pairs_with_known_types(net, built):
    _rows, root, _out_path = built
    pairs = {(pair.from_edge_id, pair.to_edge_id) for pair in turn_pairs(net, JUNCTION_ID)}

    for flow in root.findall("flow"):
        edges = flow.find("route").get("edges").split()
        assert len(edges) == 2
        assert tuple(edges) in pairs, f"flow {flow.get('id')} uses a non-existent path"
        assert flow.get("type") in VEHICLE_TYPES


def test_unknown_approach_raises_with_valid_labels(net, tmp_path):
    rows = load_rows_naive(SAMPLE_CSV)
    bad = dict(rows[0], approach="X")
    with pytest.raises(FlowBuildError) as excinfo:
        build_flows(net, JUNCTION_ID, [bad], tmp_path / "flows.xml")
    assert "N, E, S, W" in excinfo.value.message
