"""Check that every defined vehicle class may drive the intersection (AGENTS.md §6).

Some vClasses (notably ``moped``, which tricycles and e-bikes use) can be banned
on imported OSM edges depending on the source tags. A class that is banned
everywhere at the junction cannot be routed and its demand would silently
vanish, so the permission status is checked after the net is built and any
fallback is reported.

Permission semantics (SUMO 1.26.0): a vehicle may drive an edge when **any** of
its lanes allows the class — `sumolib.net.edge.Edge.allows` is exactly "has a
lane which allows the given vehicle class". So an edge is reported as banned
only when *no* lane allows the class; requiring every lane would raise false
alarms on a multi-lane road with one bus lane. The per-edge check here iterates
every lane with `Lane.allows(vClass)`, which in this sumolib version is
``vClass in lane.getPermissions()``.

The fallback (DECISION from Task 1.4) is deliberately narrow: only
``tricycle`` / ``ebike`` are remapped to ``passenger`` when banned anywhere.
Any other banned class is a stop-and-ask case, not an auto-fix (AGENTS.md §6,
§15), so it produces a warning and no remap.
"""

from app.sim.network import junction_approaches_tolerant, junction_movements, load_net
from app.vehicle_params import VEHICLE_TYPES

# DECISION (Task 1.4, verified by Task 1.9): tricycle and ebike are modelled as
# `moped`; when moped is banned anywhere, they fall back to `passenger`, which
# every netconvert-imported road allows. Remapping changes only the vClass, not
# the vehicle dimensions or speeds.
PERMISSION_FALLBACKS = {"tricycle": "passenger", "ebike": "passenger"}


def _junction_edges(net, junction_id: str) -> tuple[list[str], list[str], list[str]]:
    """Return ``(approach_edges, exit_edges, all_edges)`` for one junction.

    Approach edges come from the network inspection module (incoming, internal
    ``:``-edges excluded, a diagonal arm included under its edge id); exit edges
    are the destinations of the real lane-to-lane connections at the junction,
    de-duplicated. ``all_edges`` is approach edges followed by exits, order
    preserved and de-duplicated, so an edge used in both directions (rare) is
    still checked once.
    """
    approach_edges = [
        approach.edge_id
        for approach in junction_approaches_tolerant(
            net, junction_id, fallback_to_edge_id=True
        )[0]
    ]
    exit_edges = sorted(
        {movement.to_edge_id for movement in junction_movements(net, junction_id)}
    )
    all_edges = list(dict.fromkeys([*approach_edges, *exit_edges]))
    return approach_edges, exit_edges, all_edges


def _edge_allows(net, edge_id: str, vclass: str) -> bool:
    """True when at least one lane of `edge_id` allows `vclass`."""
    return any(lane.allows(vclass) for lane in net.getEdge(edge_id).getLanes())


def check_permissions(net_path, junction_id: str) -> dict:
    """Check every class in `VEHICLE_TYPES` on every approach and exit edge.

    Returns a report::

        {
          "junction_id": "1",
          "approach_edges": ["201", "202", "203", "204"],
          "exit_edges": ["-201", "-202", "-203", "-204"],
          "edges": [...],  # everything checked, in a deterministic order
          "classes": {
            class_id: {"vClass": ..., "banned_edges": [...], "allowed": bool},
            ...   # all 8 classes, always
          },
          "banned": {class_id: [edge_ids]},  # only classes banned somewhere
        }

    ``banned`` is what `fallback_remaps` consumes; it stays empty when every
    class is allowed on every checked edge.
    """
    net = load_net(net_path)
    approach_edges, exit_edges, edges = _junction_edges(net, junction_id)

    classes: dict[str, dict] = {}
    banned: dict[str, list[str]] = {}
    for class_id, params in VEHICLE_TYPES.items():
        vclass = params["vClass"]
        banned_edges = [
            edge_id for edge_id in edges if not _edge_allows(net, edge_id, vclass)
        ]
        classes[class_id] = {
            "vClass": vclass,
            "banned_edges": banned_edges,
            "allowed": not banned_edges,
        }
        if banned_edges:
            banned[class_id] = banned_edges

    return {
        "junction_id": junction_id,
        "approach_edges": approach_edges,
        "exit_edges": exit_edges,
        "edges": edges,
        "classes": classes,
        "banned": banned,
    }


def fallback_remaps(banned: dict[str, list[str]]) -> tuple[dict[str, str], list[str]]:
    """Turn a `banned` report into vClass remaps plus plain-language messages.

    Returns ``(remaps, warnings)``:

    * ``remaps`` maps a class id to the vClass to write instead (see
      `app.sim.vtypes.write_vtypes`). Only the classes in
      `PERMISSION_FALLBACKS` are remapped, and only when banned somewhere.
    * ``warnings`` lists every issue a human should see, in a stable order:
      an ``REMAP:`` line for each applied fallback, then one stop-and-ask line
      per other banned class (those are never auto-fixed).

    `banned` may be the ``"banned"`` entry of `check_permissions`; unknown class
    ids are ignored because they cannot be written to `vtypes.add.xml`.
    """
    remaps: dict[str, str] = {}
    warnings: list[str] = []

    for class_id in VEHICLE_TYPES:
        banned_edges = banned.get(class_id) or []
        if not banned_edges:
            continue
        vclass = VEHICLE_TYPES[class_id]["vClass"]
        edge_list = ", ".join(banned_edges)
        fallback = PERMISSION_FALLBACKS.get(class_id)
        if fallback is not None:
            remaps[class_id] = fallback
            warnings.append(
                f"REMAP: {class_id} -> {fallback} "
                f"(vClass {vclass!r} is banned on {len(banned_edges)} edge(s): "
                f"{edge_list})"
            )
        else:
            warnings.append(
                f"class {class_id!r} (vClass {vclass!r}) is banned on "
                f"{len(banned_edges)} edge(s): {edge_list}; vehicles of this "
                "class cannot route through the intersection. No automatic "
                "remap: fix the network permissions or the vClass choice with "
                "a human (AGENTS.md §6, §15)."
            )

    return remaps, warnings
