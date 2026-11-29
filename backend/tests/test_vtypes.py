"""Tests for `app.sim.vtypes.write_vtypes` (docs/tasks/phase-1.md Task 1.4)."""

from xml.etree import ElementTree

from app.sim.vtypes import write_vtypes

EXPECTED_IDS = [
    "car",
    "suv",
    "jeepney",
    "bus",
    "truck",
    "motorcycle",
    "tricycle",
    "ebike",
]


def read_vtypes(path):
    """Parse the written file and return `{id: vType element}`."""
    root = ElementTree.parse(path).getroot()
    assert root.tag == "additional"
    return {element.get("id"): element for element in root.findall("vType")}


def test_writes_the_eight_classes(tmp_path):
    out_path = write_vtypes(tmp_path / "vtypes.add.xml")

    assert out_path.exists()
    vtypes = read_vtypes(out_path)
    # Exactly these 8 ids: the demand CSV vocabulary of AGENTS.md §6/§7.
    assert sorted(vtypes) == sorted(EXPECTED_IDS)
    assert len(vtypes) == 8


def test_remap_changes_only_the_remapped_vclass(tmp_path):
    baseline_path = write_vtypes(tmp_path / "baseline.add.xml")
    remapped_path = write_vtypes(
        tmp_path / "remapped.add.xml", remaps={"ebike": "passenger"}
    )

    baseline = read_vtypes(baseline_path)
    remapped = read_vtypes(remapped_path)

    assert baseline["ebike"].get("vClass") == "moped"
    assert remapped["ebike"].get("vClass") == "passenger"

    # Every other id, and every other attribute of every id, is unchanged.
    for class_id in EXPECTED_IDS:
        for name, value in baseline[class_id].attrib.items():
            if class_id == "ebike" and name == "vClass":
                continue
            assert remapped[class_id].get(name) == value
