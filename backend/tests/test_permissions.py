"""Tests for the vClass permission check (Phase 1 Task 1.9, AGENTS.md §6).

Recorded fixture facts (SUMO 1.26.0, netconvert with
`config.NETCONVERT_BASE_OPTS`): junction id ``"1"``; approach edges N=201,
E=202, S=203, W=204; exit edges -201, -202, -203, -204; one lane per edge. The
imported OSM ways carry only ``highway=residential``, so netconvert grants
every vClass permission on all 8 edges.

Actual result on the fixture: **all 8 classes are allowed on 8/8 edges, nothing
is banned, and the moped fallback never triggers**. The remap path is therefore
covered with a synthetic banned dict instead of the fixture.
"""

from xml.etree import ElementTree

from app.sim.permissions import check_permissions, fallback_remaps
from app.sim.vtypes import write_vtypes
from app.vehicle_params import VEHICLE_TYPES

JUNCTION = "1"


def test_report_covers_all_eight_classes_and_all_fixture_edges(fixture_net):
    report = check_permissions(fixture_net, JUNCTION)

    assert report["junction_id"] == JUNCTION
    assert report["approach_edges"] == ["201", "202", "203", "204"]
    assert report["exit_edges"] == ["-201", "-202", "-203", "-204"]
    assert report["edges"] == [
        "201",
        "202",
        "203",
        "204",
        "-201",
        "-202",
        "-203",
        "-204",
    ]

    assert set(report["classes"]) == set(VEHICLE_TYPES)
    assert len(report["classes"]) == 8
    for class_id, params in VEHICLE_TYPES.items():
        assert report["classes"][class_id]["vClass"] == params["vClass"]


def test_fixture_bans_no_class(fixture_net):
    report = check_permissions(fixture_net, JUNCTION)

    # Recorded reality: netconvert allows every vClass on every fixture edge.
    assert report["banned"] == {}
    assert all(info["allowed"] for info in report["classes"].values())
    assert all(
        info["banned_edges"] == [] for info in report["classes"].values()
    )

    # Nothing banned -> no fallback, no warnings.
    assert fallback_remaps(report["banned"]) == ({}, [])


def test_fallback_remaps_only_fixes_tricycle_and_ebike():
    banned = {
        "tricycle": ["201", "-201"],
        "ebike": ["201", "-201", "-202"],
        "bus": ["202", "-202"],
    }

    remaps, warnings = fallback_remaps(banned)

    # DECISION from Task 1.4: only the two moped classes get an automatic remap.
    assert remaps == {"tricycle": "passenger", "ebike": "passenger"}
    assert len(warnings) == 3
    remap_lines = [w for w in warnings if w.startswith("REMAP:")]
    assert len(remap_lines) == 2
    assert any("tricycle -> passenger" in w for w in remap_lines)
    assert any("ebike -> passenger" in w for w in remap_lines)

    # A banned `bus` is a stop-and-ask case: warned, never auto-fixed.
    bus_lines = [w for w in warnings if w.startswith("class 'bus'")]
    assert len(bus_lines) == 1
    assert "202, -202" in bus_lines[0]
    assert "cannot route" in bus_lines[0]
    assert "human" in bus_lines[0]

    # An empty / partially empty banned dict produces nothing.
    assert fallback_remaps({}) == ({}, [])
    assert fallback_remaps({"tricycle": [], "bus": []}) == ({}, [])


def test_moped_remap_writes_passenger_vtypes(tmp_path):
    # Synthetic ban (the fixture has none): prove the fallback reaches the XML.
    remaps, _warnings = fallback_remaps({"tricycle": ["201"], "ebike": ["-203"]})

    out_path = write_vtypes(tmp_path / "vtypes.add.xml", remaps=remaps)
    root = ElementTree.parse(out_path).getroot()
    vclasses = {vt.get("id"): vt.get("vClass") for vt in root.findall("vType")}

    assert vclasses == {
        "car": "passenger",
        "suv": "passenger",
        "jeepney": "passenger",
        "bus": "bus",
        "truck": "truck",
        "motorcycle": "motorcycle",
        "tricycle": "passenger",
        "ebike": "passenger",
    }
