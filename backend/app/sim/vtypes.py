"""Write `vtypes.add.xml`, the SUMO additional file defining all vehicle types.

All parameters come from `app.vehicle_params.VEHICLE_TYPES`; this module only
serialises them. `remaps` exists because some vClasses (e.g. `moped`) can be
banned on imported OSM edges (AGENTS.md §6 "Check road permissions"), so a
class id may need a permission-safe vClass without changing its parameters.
"""

from pathlib import Path
from xml.etree import ElementTree

from app.vehicle_params import VEHICLE_TYPES

# Attributes copied verbatim from each entry of VEHICLE_TYPES into a <vType>.
VTYPE_ATTRIBUTES = (
    "vClass",
    "length",
    "width",
    "accel",
    "decel",
    "maxSpeed",
    "minGap",
)


def write_vtypes(out_path: Path, remaps: dict[str, str] = {}) -> Path:
    """Write the 8 vehicle types to `out_path` and return that path.

    `remaps` maps a class id to the vClass to use instead of the configured
    one (for example `{"ebike": "passenger"}`); it overrides the vClass for
    that id only. Every other attribute is untouched.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    root = ElementTree.Element("additional")
    for class_id, params in VEHICLE_TYPES.items():
        attributes = {"id": class_id}
        for name in VTYPE_ATTRIBUTES:
            value = params[name]
            if name == "vClass" and class_id in remaps:
                value = remaps[class_id]
            attributes[name] = str(value)
        ElementTree.SubElement(root, "vType", attributes)

    tree = ElementTree.ElementTree(root)
    tree.write(out_path, encoding="utf-8", xml_declaration=True)
    return out_path
