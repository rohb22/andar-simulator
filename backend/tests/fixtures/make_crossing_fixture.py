"""Generate the tiny deterministic 4-way crossing fixture as OSM XML.

The output (`crossing.osm.xml`, next to this file) is committed, so tests never
need network access. Run this script only to regenerate it.

Geometry (GUESS, ~200 m arms around a Muntinlupa-area junction):
    j1  junction centre
    n1  north arm end   (lat + 0.0018)
    n2  east arm end    (lon + 0.00205)
    n3  south arm end   (lat - 0.0018)
    n4  west arm end    (lon - 0.00205)

Four two-way `highway=residential` ways, each a straight 2-node stub ending at
j1. No `oneway` tag (two-way) and no `lanes` tag (netconvert default applies).

NOTE: OSM node/way ids are 64-bit integers by specification, and netconvert
enforces that ("Attribute 'id' ... is not of type long long int"), so the
symbolic names j1/n1..n4/w1..w4 are mapped to the stable numeric ids below.
The symbolic names stay in this file and in the fixture docs; the generated
net will use the numeric ids.
"""

import xml.etree.ElementTree as ET
from pathlib import Path

LAT = 14.40930  # junction latitude
LON = 121.04750  # junction longitude
DLAT = 0.0018  # north/south arm length in degrees (~200 m)
DLON = 0.00205  # east/west arm length in degrees (~200 m)

# Symbolic name -> numeric OSM id (required by the OSM format / netconvert).
NODE_IDS = {"j1": 1, "n1": 101, "n2": 102, "n3": 103, "n4": 104}
WAY_IDS = {"w1": 201, "w2": 202, "w3": 203, "w4": 204}

OUT_PATH = Path(__file__).resolve().with_name("crossing.osm.xml")


def _coord(value: float) -> str:
    """Fixed 5-decimal formatting so the output is stable across runs."""
    return f"{value:.5f}"


def build_osm() -> ET.Element:
    root = ET.Element("osm", {"version": "0.6", "generator": "andar-fixture"})

    nodes = [
        ("j1", LAT, LON),
        ("n1", LAT + DLAT, LON),
        ("n2", LAT, LON + DLON),
        ("n3", LAT - DLAT, LON),
        ("n4", LAT, LON - DLON),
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
        ("w3", "n3", "South Arm"),
        ("w4", "n4", "West Arm"),
    ]
    for way_id, arm_node, name in ways:
        way = ET.SubElement(root, "way", {"id": str(WAY_IDS[way_id]), "version": "1"})
        # Arm end first, junction last: the direction is irrelevant to
        # netconvert for a two-way residential way, but keeps the file readable.
        ET.SubElement(way, "nd", {"ref": str(NODE_IDS[arm_node])})
        ET.SubElement(way, "nd", {"ref": str(NODE_IDS["j1"])})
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
