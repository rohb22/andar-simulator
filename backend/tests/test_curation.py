"""Task C.1: the intersection curation model, its derivations and defaults.

The canonical network is the committed 4-way fixture (junction ``"1"``: approach
edges ``201`` N, ``202`` E, ``203`` S, ``204`` W). A second, session-scoped net
is the fixture plain files patched into a long intersection: the north arm is
moved onto a second centre node (``"2"``), joined to ``"1"`` by the internal
edge pair ``12``/``-12``, and a third arm (``205``) is added there. The two
centre nodes together must merge their arms and hide the internal joint.
"""

import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from app.optimize.phases import default_phases
from app.sim.build_net import PLAIN_SUFFIXES, build_from_osm, rebuild_from_plain
from app.sim.curation import (
    EdgeCuration,
    Intersection,
    arm_token_map,
    arm_tokens,
    arm_warnings,
    arms,
    default_intersection,
    kept_edges,
    load_intersection,
    movements,
    save_intersection,
    validate_intersection,
)
from app.sim.network import load_net

FIXTURE_OSM = Path(__file__).resolve().parent / "fixtures" / "crossing.osm.xml"
JUNCTION_ID = "1"
ENTERING = {"N": "201", "E": "202", "S": "203", "W": "204"}


@pytest.fixture(scope="session")
def two_junction_net(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The fixture with two joined centre nodes and six arms around them."""
    root = tmp_path_factory.mktemp("two_junction_net")
    base = root / "net" / "plain" / "base"
    build_from_osm(FIXTURE_OSM, root / "net", base)

    work = root / "two"
    work.mkdir()
    for suffix in PLAIN_SUFFIXES:
        source = Path(f"{base}.{suffix}.xml")
        if source.is_file():
            shutil.copy2(source, work / f"two.{suffix}.xml")

    nod = work / "two.nod.xml"
    text = nod.read_text(encoding="utf-8")
    text = text.replace(
        '<node id="1" x="221.10" y="199.18" type="priority"/>',
        '<node id="1" x="221.10" y="199.18" type="priority"/>\n'
        '    <node id="2" x="280.00" y="199.18" type="priority"/>\n'
        '    <node id="105" x="300.00" y="10.00" type="dead_end"/>',
    )
    nod.write_text(text, encoding="utf-8")

    edg = work / "two.edg.xml"
    text = edg.read_text(encoding="utf-8")
    text = text.replace('<edge id="-201" from="1" to="101"', '<edge id="-201" from="2" to="101"')
    text = text.replace('<edge id="201" from="101" to="1"', '<edge id="201" from="101" to="2"')
    extra = (
        '    <edge id="12" from="1" to="2" priority="3" numLanes="1" speed="13.89"/>\n'
        '    <edge id="-12" from="2" to="1" priority="3" numLanes="1" speed="13.89"/>\n'
        '    <edge id="-205" from="2" to="105" priority="3" numLanes="1" speed="13.89"/>\n'
        '    <edge id="205" from="105" to="2" priority="3" numLanes="1" speed="13.89"/>\n'
        "</edges>"
    )
    text = text.replace("</edges>", extra)
    edg.write_text(text, encoding="utf-8")

    # Let netconvert compute the connections of the patched geometry.
    for suffix in ("con", "tll"):
        path = work / f"two.{suffix}.xml"
        if path.is_file():
            path.unlink()

    net_path = root / "two.net.xml"
    rebuild_from_plain(work / "two", net_path)
    return net_path


# --- Defaults ---------------------------------------------------------------


def test_default_intersection_picks_the_largest_junction(fixture_net: Path) -> None:
    net = load_net(fixture_net)
    document = default_intersection(net)

    assert document.center_junctions == (JUNCTION_ID,)
    assert document.phase_order == ()
    assert all(entry.name is None for entry in document.edges.values())

    by_edge = {arm.edge_id: arm for arm in arms(document, net)}
    assert set(by_edge) == {
        "201", "202", "203", "204", "-201", "-202", "-203", "-204",
    }
    for label, edge_id in ENTERING.items():
        assert by_edge[edge_id].role == "entering"
        assert by_edge[edge_id].from_label == label
        assert by_edge[edge_id].lanes == 1
    for label, edge_id in ENTERING.items():
        exit_arm = by_edge[f"-{edge_id}"]
        assert exit_arm.role == "exiting"
        assert exit_arm.from_label == label


def test_explicit_centre_keeps_the_project_junction(fixture_net: Path) -> None:
    net = load_net(fixture_net)
    document = default_intersection(net, center_junctions=JUNCTION_ID)
    assert document.center_junctions == (JUNCTION_ID,)
    assert set(kept_edges(document, net).entering) == set(ENTERING.values())


# --- Names and phases -------------------------------------------------------


def test_curation_name_becomes_the_phase_name(fixture_net: Path) -> None:
    net = load_net(fixture_net)
    document = default_intersection(net, center_junctions=JUNCTION_ID)
    document = replace(
        document,
        edges={
            **document.edges,
            "201": EdgeCuration(name="X Street", role="entering"),
        },
    )

    plan = default_phases(net, JUNCTION_ID, document=document)
    assert [phase.name for phase in plan.phases] == [
        "X Street",
        "Eastbound",
        "Southbound",
        "Westbound",
    ]
    assert plan.phases[0].from_edge == "201"
    assert plan.unassigned == ()
    assert plan.warnings == ()


def test_phase_order_leads_then_natural_order(fixture_net: Path) -> None:
    net = load_net(fixture_net)
    document = default_intersection(net, center_junctions=JUNCTION_ID)
    document = replace(document, phase_order=("204", "201"))

    plan = default_phases(net, JUNCTION_ID, document=document)
    assert [phase.from_edge for phase in plan.phases] == [
        "204", "201", "202", "203",
    ]
    # Unlisted arms keep their N, E, S, W order after the ordered ones.
    assert [phase.name for phase in plan.phases] == [
        "Westbound", "Northbound", "Eastbound", "Southbound",
    ]


# --- Excluded and internal edges -------------------------------------------


def test_excluded_edge_is_absent_from_arms_movements_and_phases(
    fixture_net: Path,
) -> None:
    net = load_net(fixture_net)
    document = default_intersection(net, center_junctions=JUNCTION_ID)
    document = replace(
        document,
        edges={**document.edges, "202": EdgeCuration(role="excluded")},
    )

    assert "202" not in {arm.edge_id for arm in arms(document, net)}
    assert "202" not in set(kept_edges(document, net).entering)
    assert all(movement.from_edge_id != "202" for movement in movements(document, net))

    plan = default_phases(net, JUNCTION_ID, document=document)
    assert "202" not in {phase.from_edge for phase in plan.phases}
    assert all(
        movement[0] != "202" for phase in plan.phases for movement in phase.movements
    )
    assert all(movement[0] != "202" for movement in plan.unassigned)


def test_internal_edge_is_never_an_arm(two_junction_net: Path) -> None:
    net = load_net(two_junction_net)
    document = default_intersection(net, center_junctions=["1", "2"])
    # Even when a client lists the joint explicitly, it is not an arm.
    document = replace(
        document,
        edges={**document.edges, "12": EdgeCuration(role="entering")},
    )

    arm_ids = {arm.edge_id for arm in arms(document, net)}
    assert {"12", "-12"}.isdisjoint(arm_ids)
    assert {"201", "-201", "202", "-202", "203", "-203", "204", "-204"} <= arm_ids
    assert {"12", "-12"}.isdisjoint(
        {movement.from_edge_id for movement in movements(document, net)}
    )


def test_multi_junction_centre_merges_the_arms(two_junction_net: Path) -> None:
    net = load_net(two_junction_net)
    document = default_intersection(net, center_junctions=["1", "2"])

    assert document.center_junctions == ("1", "2")
    kept = kept_edges(document, net)
    # Junction "1" keeps E/S/W, junction "2" keeps the north arm and its own
    # third arm; the joint 12/-12 belongs to neither side.
    assert set(kept.entering) == {"201", "202", "203", "204", "205"}
    assert set(kept.exiting) == {"-201", "-202", "-203", "-204", "-205"}


# --- Warnings ---------------------------------------------------------------


def test_diagonal_arm_warns_only_while_it_is_unnamed(
    diagonal_arm_net: Path,
) -> None:
    """Only a kept, unnamed diagonal entering arm asks the human for an action."""
    net = load_net(diagonal_arm_net)
    document = default_intersection(net, center_junctions=JUNCTION_ID)

    unnamed = arms(document, net)
    diagonal = next(arm for arm in unnamed if arm.edge_id == "201")
    assert diagonal.name is None
    assert diagonal.from_label is None
    assert arm_warnings(unnamed) == [
        "arm 201 has no compass label and no name — name it (or use 'edge:201' "
        "in your CSV) so demand and plans can refer to it."
    ]

    # The human named it: nothing to warn about.
    named_document = replace(
        document,
        edges={
            **document.edges,
            "201": EdgeCuration(name="Soldiers Road", role="entering"),
        },
    )
    assert arm_warnings(arms(named_document, net)) == []

    # The human excluded it: it is not part of the intersection any more.
    excluded_document = replace(
        document,
        edges={**document.edges, "201": EdgeCuration(role="excluded")},
    )
    assert arm_warnings(arms(excluded_document, net)) == []


# --- Token map ---------------------------------------------------------------


def test_arm_token_map_keys_entering_and_exiting_edges(
    diagonal_arm_net: Path,
) -> None:
    """The metric key map is the demand token map, extended to the exits."""
    net = load_net(diagonal_arm_net)
    document = default_intersection(net, center_junctions=JUNCTION_ID)
    named = replace(
        document,
        edges={
            **document.edges,
            "201": EdgeCuration(name="Soldiers Road", role="entering"),
        },
    )

    tokens = arm_token_map(net, named)
    entering = [arm for arm in arms(named, net) if arm.role == "entering"]
    # Entering tokens are byte-for-byte the demand tokens (same rule/source).
    assert {edge_id: tokens[edge_id] for edge_id in arm_tokens(entering)} == (
        arm_tokens(entering)
    )
    assert tokens["201"] == "Soldiers Road"
    # Every kept exiting edge is covered too, and no token is ambiguous.
    assert {"-201", "-202", "-203", "-204"} <= set(tokens)
    assert len(set(tokens.values())) == len(tokens)


# --- Validation -------------------------------------------------------------


def _valid_document(fixture_net: Path) -> Intersection:
    return default_intersection(load_net(fixture_net), center_junctions=JUNCTION_ID)


def test_validation_rejects_unknown_junction_with_a_plain_message(
    fixture_net: Path,
) -> None:
    net = load_net(fixture_net)
    document = replace(_valid_document(fixture_net), center_junctions=("999",))
    with pytest.raises(ValueError, match="junction '999' is not in this network"):
        validate_intersection(net, document)


def test_validation_rejects_unknown_edge(fixture_net: Path) -> None:
    net = load_net(fixture_net)
    document = _valid_document(fixture_net)
    document = replace(
        document, edges={**document.edges, "999": EdgeCuration(role="entering")}
    )
    with pytest.raises(ValueError, match="edge '999' is not in this network"):
        validate_intersection(net, document)


def test_validation_rejects_an_unknown_role(fixture_net: Path) -> None:
    net = load_net(fixture_net)
    document = _valid_document(fixture_net)
    document = replace(
        document,
        edges={**document.edges, "201": EdgeCuration(role="sideways")},
    )
    with pytest.raises(ValueError, match="unknown role 'sideways'"):
        validate_intersection(net, document)


def test_validation_rejects_an_edge_away_from_the_centre(fixture_net: Path) -> None:
    net = load_net(fixture_net)
    # Junction 101 is a dead end; edge 202 (from 102 into 1) does not touch it.
    document = Intersection(
        center_junctions=("101",),
        edges={"202": EdgeCuration(role="entering")},
        phase_order=(),
    )
    with pytest.raises(ValueError, match="does not touch the centre junction"):
        validate_intersection(net, document)


def test_validation_rejects_a_non_entering_phase_order(fixture_net: Path) -> None:
    net = load_net(fixture_net)
    document = replace(_valid_document(fixture_net), phase_order=("-201",))
    with pytest.raises(ValueError, match="not a kept entering edge"):
        validate_intersection(net, document)

    excluded = replace(
        _valid_document(fixture_net),
        edges={**_valid_document(fixture_net).edges, "202": EdgeCuration(role="excluded")},
        phase_order=("202",),
    )
    with pytest.raises(ValueError, match="not a kept entering edge"):
        validate_intersection(net, excluded)


# --- Storage ----------------------------------------------------------------


def test_store_and_load_roundtrip(fixture_net: Path, tmp_path: Path) -> None:
    document = _valid_document(fixture_net)
    document = replace(
        document,
        edges={**document.edges, "201": EdgeCuration(name="X Street", role="entering")},
        phase_order=("201", "204"),
    )
    path = save_intersection(tmp_path / "net" / "intersection.json", document)

    assert load_intersection(path) == document
    stored = (tmp_path / "net" / "intersection.json").read_text(encoding="utf-8")
    assert stored.startswith("{")
    assert '"center_junctions"' in stored
    assert load_intersection(tmp_path / "missing.json") is None
