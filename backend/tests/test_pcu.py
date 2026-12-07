"""Tests for the PCU weights and saturation flow (docs/tasks/phase-2.md Task 2.5).

These values are all GUESS placeholders pending a cited source (AGENTS §6), so
the tests only guard the shape and sanity of the constants: every vehicle class
in the demand vocabulary must have a weight, the weights must be physically
meaningful (strictly positive), and the lane saturation flow must be positive.
"""

from app.vehicle_params import PCU, SATURATION_FLOW_VPH_PER_LANE, VEHICLE_TYPES


def test_pcu_keys_match_vehicle_classes():
    """`PCU` covers exactly the 8 class ids of `VEHICLE_TYPES`, no more, no less."""
    assert sorted(PCU) == sorted(VEHICLE_TYPES)
    assert len(PCU) == 8


def test_pcu_values_are_positive():
    """A non-positive PCU weight would silently break the Webster flow ratios."""
    for class_id, weight in PCU.items():
        assert weight > 0, f"PCU[{class_id!r}] must be > 0, got {weight}"


def test_saturation_flow_is_positive():
    """`SATURATION_FLOW_VPH_PER_LANE` divides the flow ratio in Task 2.6."""
    assert SATURATION_FLOW_VPH_PER_LANE > 0
