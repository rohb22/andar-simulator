"""Tests for compass labelling and turn classification on the fixture crossing."""

import pytest

from app.sim.network import (
    UTurnNotSupported,
    approach_label,
    classify_turn,
    junction_approaches,
    load_net,
    turn_pairs,
)

# Junction id recorded in Task 1.2 for backend/tests/fixtures/crossing.osm.xml.
JUNCTION_ID = "1"


@pytest.fixture(scope="session")
def net(fixture_net):
    """Load the session fixture net once; the net itself is built only once."""
    return load_net(fixture_net)


def _approach(net, label):
    return next(a for a in junction_approaches(net, JUNCTION_ID) if a.label == label)


def _pair(net, from_label, to_label=None, turn=None):
    """Find one turn pair by its compass labels (or by approach and turn)."""
    return next(
        p
        for p in turn_pairs(net, JUNCTION_ID)
        if p.from_label == from_label
        and (to_label is None or p.to_label == to_label)
        and (turn is None or p.turn == turn)
    )


def test_four_cardinal_approaches(net):
    approaches = junction_approaches(net, JUNCTION_ID)
    assert {a.label for a in approaches} == {"N", "E", "S", "W"}
    assert len(approaches) == 4
    # The fixture ways have no `lanes` tag, so netconvert gives one lane each.
    assert all(a.lane_count == 1 for a in approaches)


def test_labels_are_unique(net):
    labels = [a.label for a in junction_approaches(net, JUNCTION_ID)]
    assert len(labels) == len(set(labels))


def test_twelve_turn_pairs(net):
    pairs = turn_pairs(net, JUNCTION_ID)
    assert len(pairs) == 12
    # One physical movement per (approach edge, exit edge), no duplicates.
    movements = {(p.from_edge_id, p.to_edge_id) for p in pairs}
    assert len(movements) == 12


def test_every_approach_has_left_through_right(net):
    pairs = turn_pairs(net, JUNCTION_ID)
    for label in ("N", "E", "S", "W"):
        turns = [p.turn for p in pairs if p.from_label == label]
        assert sorted(turns) == ["L", "R", "T"], f"approach {label} has {turns}"
        assert len(turns) == 3


def test_north_to_east_is_left(net):
    # North-approach traffic heads south, so the east exit is on its left.
    north = _approach(net, "N")
    pair = _pair(net, "N", to_label="E")
    assert classify_turn(net, net.getEdge(north.edge_id), net.getEdge(pair.to_edge_id)) == "L"


def test_north_to_west_is_right(net):
    north = _approach(net, "N")
    pair = _pair(net, "N", to_label="W")
    assert classify_turn(net, net.getEdge(north.edge_id), net.getEdge(pair.to_edge_id)) == "R"


def test_north_to_south_is_through(net):
    north = _approach(net, "N")
    pair = _pair(net, "N", to_label="S")
    assert classify_turn(net, net.getEdge(north.edge_id), net.getEdge(pair.to_edge_id)) == "T"


def test_uturn_raises(net):
    # The outgoing edge that returns to the north arm's far node is the reverse
    # of the north approach: same geometry, opposite direction.
    north = _approach(net, "N")
    from_edge = net.getEdge(north.edge_id)
    reverse = next(
        edge
        for edge in net.getNode(JUNCTION_ID).getOutgoing()
        if not edge.getID().startswith(":")
        and edge.getToNode().getID() == from_edge.getFromNode().getID()
    )
    with pytest.raises(UTurnNotSupported):
        classify_turn(net, from_edge, reverse)


def test_approach_label_matches_pair_label(net):
    # Every approach edge keeps the same label whichever function reads it.
    for approach in junction_approaches(net, JUNCTION_ID):
        assert approach.label == approach_label(net.getEdge(approach.edge_id))
