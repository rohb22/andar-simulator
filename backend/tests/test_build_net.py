"""Task 1.3: netconvert wrapper — import OSM, write plain XML, rebuild a net.

All builds go into pytest's `tmp_path`; nothing is written under `data/`.
Observed on the committed fixture (`backend/tests/fixtures/crossing.osm.xml`)
with `config.NETCONVERT_BASE_OPTS`: 8 real road edges (ids `201`-`204` and
their reverses `-201`-`-204`). Internal `:...` edges are not asserted on; the
base opts change their number (22 `<edge>` elements total here) without
changing the 8 real ones.
"""

from pathlib import Path
from xml.etree import ElementTree

from app.sim.build_net import build_from_osm, rebuild_from_plain

FIXTURE_OSM = Path(__file__).resolve().parent / "fixtures" / "crossing.osm.xml"
PLAIN_SUFFIXES = ("nod", "edg", "con", "tll", "typ")


def _real_edges(net_path: Path) -> list[str]:
    """Return ids of real road edges (netconvert's internal edges start with ':')."""
    root = ElementTree.parse(net_path).getroot()
    return [
        edge.get("id", "")
        for edge in root.findall("edge")
        if not edge.get("id", "").startswith(":")
    ]


def _build_once(tmp_path: Path) -> tuple[Path, Path]:
    net_dir = tmp_path / "net"
    plain_prefix = tmp_path / "plain" / "base"
    net_path = build_from_osm(FIXTURE_OSM, net_dir, plain_prefix)
    return net_path, plain_prefix


def test_build_from_osm_writes_parsable_net(tmp_path: Path) -> None:
    net_path, _ = _build_once(tmp_path)

    assert net_path == tmp_path / "net" / "net.net.xml"
    assert net_path.is_file()
    root = ElementTree.parse(net_path).getroot()
    assert root.tag == "net"

    # netconvert exits nonzero (or prints `Error`) on a bad network and the
    # helper then raises SumoError, so reaching this point means a clean build.
    # 8 real edges observed on the fixture with NETCONVERT_BASE_OPTS.
    assert len(_real_edges(net_path)) == 8


def test_build_from_osm_writes_five_plain_files(tmp_path: Path) -> None:
    _, plain_prefix = _build_once(tmp_path)

    for suffix in PLAIN_SUFFIXES:
        plain_path = Path(f"{plain_prefix}.{suffix}.xml")
        assert plain_path.is_file(), f"missing plain file {plain_path}"
        ElementTree.parse(plain_path)  # must be well-formed XML

    assert plain_prefix.parent == tmp_path / "plain"


def test_rebuild_from_plain(tmp_path: Path) -> None:
    net_path, plain_prefix = _build_once(tmp_path)
    rebuilt_path = tmp_path / "rebuilt.net.xml"

    rebuild_from_plain(plain_prefix, rebuilt_path)

    assert rebuilt_path.is_file()
    ElementTree.parse(rebuilt_path)
    assert len(_real_edges(rebuilt_path)) == len(_real_edges(net_path)) == 8


def test_build_is_idempotent_in_same_dir(tmp_path: Path) -> None:
    first, plain_prefix = _build_once(tmp_path)
    first_mtime = first.stat().st_mtime_ns

    second = build_from_osm(FIXTURE_OSM, tmp_path / "net", plain_prefix)

    assert second == first
    assert second.stat().st_mtime_ns >= first_mtime  # overwritten, not stale
    assert len(_real_edges(second)) == 8
    for suffix in PLAIN_SUFFIXES:
        assert Path(f"{plain_prefix}.{suffix}.xml").is_file()
