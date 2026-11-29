"""Pytest bootstrap: make the ``app`` package importable from any working directory."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# The committed, deterministic 4-way intersection fixture (Task 1.2).
FIXTURE_OSM = Path(__file__).resolve().parent / "fixtures" / "crossing.osm.xml"


@pytest.fixture(scope="session")
def fixture_net(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build the fixture OSM into a SUMO net once per test session.

    Returns the `.net.xml` path; tests load it with `app.sim.network.load_net`.
    Built into pytest's session temp dir so no generated files land in the repo.
    """
    from app.sim.build_net import build_from_osm

    root = tmp_path_factory.mktemp("fixture_net")
    return build_from_osm(FIXTURE_OSM, root / "net", root / "plain" / "base")
