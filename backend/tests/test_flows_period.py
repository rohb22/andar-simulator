"""Tests for period flows (Task 2.4): expanded or real rows -> one routes file.

The arithmetic is the point of this module: a period's flows must reproduce the
average rate of the bins actually counted for it, scaled onto the capped
warm-up + evaluation window that will be simulated.
"""

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from app.config import PERIODS
from app.demand.csv_parse import CountsRow, parse_counts
from app.demand.expand import expand_counts
from app.demand.flows import FlowBuildError, build_period_flows
from app.sim.network import (
    junction_approaches,
    junction_movements,
    load_net,
    turn_pairs,
)
from app.sim.run import SimRunner
from app.sim.vtypes import write_vtypes

# Junction id recorded in Task 1.2 for backend/tests/fixtures/crossing.osm.xml.
JUNCTION_ID = "1"
SIMPLE_APPROACH_CSV = (
    Path(__file__).resolve().parent / "fixtures" / "demand_simple_approach.csv"
)

AM_PEAK = next(period for period in PERIODS if period[0] == "am_peak")
NIGHT = next(period for period in PERIODS if period[0] == "night")

HOUR = 3600


@pytest.fixture(scope="session")
def net(fixture_net):
    """Load the session fixture net once (same pattern as test_flows.py)."""
    return load_net(fixture_net)


def _row(approach, turn, class_id, start_hour, end_hour, count) -> CountsRow:
    """One full-format row; hours are clock hours (7 -> 07:00)."""
    return CountsRow(
        None,
        approach,
        turn,
        int(start_hour * HOUR),
        int(end_hour * HOUR),
        class_id,
        count,
    )


def _flows(out_path) -> list[ET.Element]:
    return ET.parse(out_path).getroot().findall("flow")


def test_period_rate_is_the_average_of_the_covered_bins(net, tmp_path):
    # Two 1-hour bins assigned to am_peak: 07:00-08:00 = 300 veh,
    # 08:00-09:00 = 100 veh. covered_seconds = 3600 + 3600 = 7200, so
    #   rate   = (300 + 100) * 3600 / 7200 = 200 veh/h
    #   number = round(200 * (300 + 1800) / 3600) = round(116.666...) = 117
    rows = [
        _row("N", "T", "car", 7, 8, 300),
        _row("N", "T", "car", 8, 9, 100),
    ]

    out_path = build_period_flows(
        net, JUNCTION_ID, rows, AM_PEAK, warmup_s=300, eval_s=1800,
        out_path=tmp_path / "am_peak.xml",
    )

    flows = _flows(out_path)
    assert len(flows) == 1  # one movement -> one flow, bins aggregated
    assert flows[0].get("id") == "f_N_T_car"
    assert flows[0].get("number") == "117"
    # The rate is uniform over warm-up + evaluation, never over the count bins.
    assert (flows[0].get("begin"), flows[0].get("end")) == ("0", "2100")


def test_night_bins_on_both_sides_of_midnight_share_one_flow_set(net, tmp_path):
    # 22:00-23:00 and 05:00-06:00 both belong to `night` (its window wraps
    # midnight). They do not overlap, so covered_seconds = 3600 + 3600 = 7200:
    #   rate   = (40 + 60) * 3600 / 7200 = 50 veh/h
    #   number = round(50 * 2100 / 3600) = round(29.166...) = 29
    rows = [
        _row("N", "T", "car", 22, 23, 40),
        _row("N", "T", "car", 5, 6, 60),
        _row("N", "T", "car", 17, 18, 999),  # pm_peak: must not leak into night
    ]

    out_path = build_period_flows(
        net, JUNCTION_ID, rows, NIGHT, warmup_s=300, eval_s=1800,
        out_path=tmp_path / "night.xml",
    )

    flows = _flows(out_path)
    assert len(flows) == 1
    assert flows[0].get("id") == "f_N_T_car"
    assert flows[0].get("number") == "29"


def test_approach_map_remaps_csv_labels(net, tmp_path):
    # The CSV says "NE"; the network says "N". Mapped before the lookup, so the
    # flow is written against N's edge:
    #   rate   = 300 * 3600 / 3600 = 300 veh/h
    #   number = round(300 * 2100 / 3600) = round(175.0) = 175
    rows = [_row("NE", "T", "car", 7, 8, 300)]

    out_path = build_period_flows(
        net, JUNCTION_ID, rows, AM_PEAK, warmup_s=300, eval_s=1800,
        out_path=tmp_path / "mapped.xml", approach_map={"NE": "N"},
    )

    flows = _flows(out_path)
    assert [flow.get("id") for flow in flows] == ["f_N_T_car"]
    assert flows[0].get("number") == "175"


def test_unmapped_approach_raises_with_valid_labels_and_mapping_hint(net, tmp_path):
    rows = [_row("NE", "T", "car", 7, 8, 300)]

    with pytest.raises(FlowBuildError) as excinfo:
        build_period_flows(
            net, JUNCTION_ID, rows, AM_PEAK, warmup_s=300, eval_s=1800,
            out_path=tmp_path / "bad.xml",
        )

    message = excinfo.value.message
    assert "N, E, S, W" in message  # the valid labels
    assert "approach mapping" in message  # the mapping-step hint
    assert "'NE'" in message
    # Nothing was written: a half-built routes file must never be simulated.
    assert not (tmp_path / "bad.xml").exists()


def test_user_named_arms_get_valid_unique_sumo_ids(net, fixture_net, tmp_path):
    # Curated arm names come from humans and contain spaces ("Charoen Rat
    # Road"), which SUMO rejects inside an XML id. Every emitted flow id must be
    # a valid, unique SUMO id; display names are unaffected.
    arms = {
        approach.label: approach.edge_id
        for approach in junction_approaches(net, JUNCTION_ID)
    }
    approach_edges = {
        "Charoen Rat Road": arms["N"],
        "Charoen  Rat Road": arms["E"],  # extra space collapses: same slug as first
    }
    rows = [
        _row("Charoen Rat Road", "T", "car", 7, 8, 300),
        _row("Charoen  Rat Road", "T", "car", 7, 8, 120),
    ]

    out_path = build_period_flows(
        net, JUNCTION_ID, rows, AM_PEAK, warmup_s=0, eval_s=60,
        out_path=tmp_path / "curated.xml",
        movements=junction_movements(net, JUNCTION_ID),
        approach_edges=approach_edges,
    )

    flows = _flows(out_path)
    assert len(flows) == 2
    ids = [flow.get("id") for flow in flows]
    assert all(re.fullmatch(r"[A-Za-z0-9_.-]+", flow_id) for flow_id in ids), ids
    assert len(ids) == len(set(ids)), ids
    # Both names slugify to the same base, so the collision gets a stable suffix.
    assert ids == ["f_Charoen_Rat_Road_T_car", "f_Charoen_Rat_Road_T_car_2"]

    # The real check: SUMO accepts the file (it aborted on the invalid id before).
    output = SimRunner().run(
        net_path=fixture_net,
        routes_path=out_path,
        additional_paths=[write_vtypes(tmp_path / "vtypes.add.xml")],
        out_dir=tmp_path / "run",
        seed=1,
        begin_s=0,
        end_s=60,
    )
    assert output.returncode == 0, output.stderr_tail
    assert "Invalid flow id" not in output.stderr_tail


def test_expanded_simple_approach_counts_build_am_flows(net, fixture_net, tmp_path):
    counts = parse_counts(SIMPLE_APPROACH_CSV.read_text(encoding="utf-8"))
    assert counts.ok and counts.format == "simple_approach"

    approaches = [
        approach.label
        for approach in junction_approaches(load_net(fixture_net), JUNCTION_ID)
    ]
    expanded = expand_counts(counts, approaches)

    # Only the 07:00-08:00 rows belong to am_peak; the 17:00-18:00 rows are
    # pm_peak and must be ignored by the period filter.
    am_rows = [row for row in expanded.rows if row.time_start_s == 7 * HOUR]
    assert am_rows and all(row.time_end_s == 8 * HOUR for row in am_rows)

    warmup_s, eval_s = 600, 1800
    window_s = warmup_s + eval_s

    out_path = build_period_flows(
        net, JUNCTION_ID, expanded.rows, AM_PEAK, warmup_s, eval_s,
        tmp_path / "am_peak.xml",
    )

    # The file parses and every written path is a real turn pair.
    flows = _flows(out_path)
    pairs = {(pair.from_edge_id, pair.to_edge_id) for pair in turn_pairs(net, JUNCTION_ID)}
    for flow in flows:
        edges = flow.find("route").get("edges").split()
        assert tuple(edges) in pairs, f"flow {flow.get('id')} is not a real turn pair"

    # Expanded movement totals, from the same rows the flows were built from.
    expected: dict[tuple[str, str, str], int] = {}
    for row in am_rows:
        key = (row.approach, row.turn, row.vehicle_class)
        expected[key] = expected.get(key, 0) + row.count
    assert len(flows) == len(expected)

    produced: dict[tuple[str, str, str], int] = {}
    for flow in flows:
        approach, turn, class_id = flow.get("id").removeprefix("f_").split("_")
        produced[(approach, turn, class_id)] = int(flow.get("number"))
    assert produced.keys() == expected.keys()

    # Each group's rate is its count * 3600 / 3600 veh/h (one covered hour),
    # so number = round(count * 2400 / 3600); rounding may move it by at most 1.
    for key, count in expected.items():
        assert abs(produced[key] - count * window_s / HOUR) <= 1, key

    # In total the written demand reproduces the expanded AM total scaled to the
    # window: 1020 * 2400 / 3600 = 680 veh, within 1 per rounding group.
    assert sum(expected.values()) == 1020
    assert abs(sum(produced.values()) - 1020 * window_s / HOUR) <= len(expected)
