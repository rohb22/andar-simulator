"""Generate the tiny deterministic T-junction fixture as OSM XML (T.1).

The real "soldiers" intersection is a T (three arms): a north stem meeting an
east-west road. The committed output (`t_junction.osm.xml`, next to this file)
is what the T-junction tests build: the stem approach has no through movement,
so the assumed turn split must be restricted to the movements that exist.

Geometry (same GUESS coordinates as `crossing.osm.xml`, minus the south arm):
    j   junction centre        14.40930 / 121.04750
    n1  north arm end          lat + 0.0018   (~200 m stem)
    n2  east arm end           lon + 0.00205  (~200 m)
    n3  west arm end           lon - 0.00205  (~200 m)

Three two-way `highway=residential` ways, each a straight 2-node stub ending at
`j`. No `oneway` tag (two-way), no `lanes` tag (netconvert default applies), so
netconvert builds a `priority` junction with the movements N->E, N->W, E->W,
E->N, W->E, W->N — and no southbound through from the stem.

NOTE: OSM node/way ids are 64-bit integers by specification and netconvert
enforces that, so the symbolic names are mapped to the stable numeric ids below;
the generated net uses the numeric ids (junction id ``"1"``).
"""

import xml.etree.ElementTree as ET
from pathlib import Path

LAT = 14.40930  # junction latitude
LON = 121.04750  # junction longitude
DLAT = 0.0018  # north/south arm length in degrees (~200 m)
DLON = 0.00205  # east/west arm length in degrees (~200 m)

# Symbolic name -> numeric OSM id (required by the OSM format / netconvert).
NODE_IDS = {"j": 1, "n1": 101, "n2": 102, "n3": 103}
WAY_IDS = {"w1": 201, "w2": 202, "w3": 203}

OUT_PATH = Path(__file__).resolve().with_name("t_junction.osm.xml")


def _coord(value: float) -> str:
    """Fixed 5-decimal formatting so the output is stable across runs."""
    return f"{value:.5f}"


def build_osm() -> ET.Element:
    root = ET.Element("osm", {"version": "0.6", "generator": "andar-fixture"})

    nodes = [
        ("j", LAT, LON),
        ("n1", LAT + DLAT, LON),
        ("n2", LAT, LON + DLON),
        ("n3", LAT, LON - DLON),
    ]
    for node_id, lat, lon in nodes:
        ET.SubElement(
            root,
            "node",
            {
                "id": str(NODE_IDS[node_id]),
                "lat": _coord(lat),
                "lon": _coord(lon),
                "version": "1",
            },
        )

    ways = [
        ("w1", "n1", "North Arm"),
        ("w2", "n2", "East Arm"),
        ("w3", "n3", "West Arm"),
    ]
    for way_id, arm_node, name in ways:
        way = ET.SubElement(root, "way", {"id": str(WAY_IDS[way_id]), "version": "1"})
        # Arm end first, junction last: the direction is irrelevant to
        # netconvert for a two-way residential way, but keeps the file readable.
        ET.SubElement(way, "nd", {"ref": str(NODE_IDS[arm_node])})
        ET.SubElement(way, "nd", {"ref": str(NODE_IDS["j"])})
        ET.SubElement(way, "tag", {"k": "highway", "v": "residential"})
        ET.SubElement(way, "tag", {"k": "name", "v": name})

    ET.indent(root, space="  ")
    return root


def main() -> int:
    tree = ET.ElementTree(build_osm())
    tree.write(OUT_PATH, encoding="utf-8", xml_declaration=True)
    print(f"wrote {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
