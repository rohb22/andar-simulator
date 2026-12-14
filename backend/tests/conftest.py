"""Pytest bootstrap: make the ``app`` package importable from any working directory."""

import os

# Tests exercise the original, thorough simulation budget. The installed field
# app defaults to the smaller budget; keeping tests on thorough preserves the
# hand-computed expectations and separately checks the field profile values.
os.environ.setdefault("ANDAR_PROFILE", "thorough")

import math
import shutil
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# The committed, deterministic 4-way intersection fixture (Task 1.2).
FIXTURE_OSM = Path(__file__).resolve().parent / "fixtures" / "crossing.osm.xml"

# The real "soldiers" intersection has an approach at ~30.6 degrees from north,
# outside the N/E/S/W ±45-degree windows (addendum D.1). These tests need the
# same shape from the committed fixture: node 101 (the north arm end) is moved
# onto that bearing and the network is rebuilt from the patched plain files.
DIAGONAL_ARM_DEGREES = 30.6
DIAGONAL_ARM_METRES = 200.0


@pytest.fixture(scope="session")
def fixture_net(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build the fixture OSM into a SUMO net once per test session.

    Returns the `.net.xml` path; tests load it with `app.sim.network.load_net`.
    Built into pytest's session temp dir so no generated files land in the repo.
    """
    from app.sim.build_net import build_from_osm

    root = tmp_path_factory.mktemp("fixture_net")
    return build_from_osm(FIXTURE_OSM, root / "net", root / "plain" / "base")


@pytest.fixture(scope="session")
def diagonal_arm_net(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The fixture network with its north arm moved onto a ~30.6-degree bearing.

    Built once per session: the fixture OSM is imported, node 101 of the plain
    `.nod.xml` is moved `DIAGONAL_ARM_METRES` from the centre node at
    `DIAGONAL_ARM_DEGREES` east of north, and the network is rebuilt from those
    plain files (`rebuild_from_plain`, the same path a network edit takes).
    Returns the rebuilt `.net.xml`; tests copy it into a project folder.
    """
    from app.sim.build_net import PLAIN_SUFFIXES, build_from_osm, rebuild_from_plain

    root = tmp_path_factory.mktemp("diagonal_arm_net")
    base = root / "net" / "plain" / "base"
    build_from_osm(FIXTURE_OSM, root / "net", base)

    work = root / "diagonal"
    work.mkdir()
    for suffix in PLAIN_SUFFIXES:
        source = Path(f"{base}.{suffix}.xml")
        if source.is_file():
            shutil.copy2(source, work / f"diagonal.{suffix}.xml")

    nod = work / "diagonal.nod.xml"
    tree = ET.parse(nod)
    nodes = {node.get("id"): node for node in tree.getroot().iter("node")}
    centre = nodes["1"]
    centre_x, centre_y = float(centre.get("x")), float(centre.get("y"))
    arm = nodes["101"]
    arm.set(
        "x",
        f"{centre_x + DIAGONAL_ARM_METRES * math.sin(math.radians(DIAGONAL_ARM_DEGREES)):.2f}",
    )
    arm.set(
        "y",
        f"{centre_y + DIAGONAL_ARM_METRES * math.cos(math.radians(DIAGONAL_ARM_DEGREES)):.2f}",
    )
    tree.write(nod, encoding="utf-8", xml_declaration=True)

    net_path = root / "diagonal.net.xml"
    rebuild_from_plain(work / "diagonal", net_path)
    return net_path
