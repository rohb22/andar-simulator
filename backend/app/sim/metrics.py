"""Turn SUMO's four output files into one per-approach metrics dict.

Scope is docs/tasks/phase-1.md Task 1.8. `summarize` is the single entry point
the rest of the backend uses: it joins `tripinfo.xml` (one row per vehicle that
finished) with `vehroute.xml` (each vehicle's edges) by vehicle ``id``, so a
vehicle's delay can be charged to the approach (and movement) it actually
started from. Approach labels come from `app.sim.network` (Task 1.5), never from
edge names, so this works on any imported OSM network.

Formats below were re-verified against SUMO 1.26.0 output before writing this
module; every name matches docs/tasks/phase-1.md Task 1.8 step 1:

* ``tripinfo.xml``: ``<tripinfo id=.. depart=.. duration=.. waitingTime=..
  timeLoss=../>`` inside ``<tripinfos>``.
* ``vehroute.xml``: ``<vehicle id=.. depart=..><route edges=".."/></vehicle>``.
* ``queue.xml``: ``<queue-export><data timestep=".."><lanes><lane id=".."
  queueing_length=".." .../></lanes></data>...</queue-export>`` — one ``data``
  element per timestep and the timestep is an ATTRIBUTE (this differs from
  older SUMO releases and was fixed for 1.26.0 in Task 1.7).
* ``stats.xml``: ``<vehicles loaded inserted running waiting/>``,
  ``<teleports total/>``, ``<safety collisions/>`` and
  ``<vehicleTripStatistics waitingTime/>`` (SUMO's mean waiting time).

Two honest limitations, both visible in the numbers rather than hidden:

* Delay is ``tripinfo/@timeLoss``, SUMO's own definition (extra travel time
  versus an unimpeded trip), in seconds.
* Queue length is metres of standing queue divided by
  `config.EFFECTIVE_VEHICLE_LENGTH_M`, a GUESS conversion (AGENTS.md §6), so
  ``*_queue_veh`` values are approximations, not vehicle counts.
"""

import math
from collections import Counter, defaultdict
from pathlib import Path
from xml.etree import ElementTree

from app import config
from app.sim.network import classify_turn, junction_approaches_tolerant, load_net

# Unit conversion, not a model parameter (same convention as
# app/demand/flows.py): vehicles per simulated second -> vehicles per hour.
_SECONDS_PER_HOUR = 3600


def _root(path) -> ElementTree.Element:
    """Parse one SUMO output file and return its root element."""
    return ElementTree.parse(str(path)).getroot()


def _float_attr(element: ElementTree.Element, name: str, default: float = 0.0) -> float:
    """Read a numeric attribute, treating a missing or empty value as `default`.

    SUMO writes ``vaporized=""`` for a normal trip and omits some optional
    attributes, so a bare ``float()`` would fail on valid output.
    """
    value = element.get(name)
    if value is None or value == "":
        return default
    return float(value)


def _int_attr(element: ElementTree.Element, name: str) -> int:
    """Read an integer attribute; SUMO writes counts without decimals."""
    value = element.get(name)
    if value is None:
        raise ValueError(f"element <{element.tag}> has no {name!r} attribute")
    return int(float(value))


def _mean(values) -> float:
    """Arithmetic mean, with 0.0 for an empty series.

    An empty series only happens when nothing completed inside the window; the
    caller sees that as ``completed == 0`` (Task 1.10 exits 1 on it), so 0.0
    here is a marker, not a claim that delay was zero.
    """
    values = list(values)
    if not values:
        return 0.0
    return math.fsum(values) / len(values)


def _tripinfo_elements(path, warmup_s: float) -> list[ElementTree.Element]:
    """Trip rows whose ``depart`` is inside the evaluation window."""
    return [
        row
        for row in _root(path).findall("tripinfo")
        if _float_attr(row, "depart") >= warmup_s
    ]


def parse_tripinfo(path, warmup_s: float) -> dict:
    """Summarise completed trips that departed at or after `warmup_s`.

    Returns ``n_completed``, ``avg_timeLoss_s`` and ``avg_wait_s``. Warm-up is
    excluded because congestion building up during it is not the period being
    evaluated (AGENTS.md §11).
    """
    rows = _tripinfo_elements(path, warmup_s)
    return {
        "n_completed": len(rows),
        "avg_timeLoss_s": _mean(_float_attr(row, "timeLoss") for row in rows),
        "avg_wait_s": _mean(_float_attr(row, "waitingTime") for row in rows),
    }


def _vehroute_edges(path, warmup_s: float) -> dict[str, tuple[str, str]]:
    """Map vehicle id -> ``(first_edge, last_edge)`` for the evaluation window.

    The whole edge list is not kept: Phase 1 flows are embedded two-edge routes
    (approach -> exit, Task 1.6), so the first edge is the approach a vehicle
    entered from and the last edge is where it left the intersection.
    """
    edges_by_vehicle: dict[str, tuple[str, str]] = {}
    for vehicle in _root(path).findall("vehicle"):
        if _float_attr(vehicle, "depart") < warmup_s:
            continue
        route = vehicle.find("route")
        if route is None:
            continue
        edges = (route.get("edges") or "").split()
        if len(edges) < 2:
            # A trip that never left its first edge cannot be attributed a
            # movement; leaving it out is reported by the caller's counts.
            continue
        vehicle_id = vehicle.get("id")
        if vehicle_id is None:
            continue
        edges_by_vehicle[vehicle_id] = (edges[0], edges[-1])
    return edges_by_vehicle


def parse_vehroute(path, warmup_s: float) -> dict[tuple[str, str], int]:
    """Count vehicles per ``(first_edge, last_edge)`` pair in the eval window."""
    return dict(Counter(_vehroute_edges(path, warmup_s).values()))


def parse_queue(path, warmup_s: float, effective_len_m: float) -> dict[str, dict]:
    """Mean and peak queue in vehicles per edge, over the eval window.

    Every ``<data>`` element is one timestep. Per timestep the standing queue of
    each lane (``queueing_length``, metres) is divided by `effective_len_m` and
    summed per edge (lane id minus its trailing ``_N``). Edges absent from a
    timestep queued nothing then, so their mean divides by *all* counted
    timesteps; internal junction lanes (ids starting with ``:``) are skipped
    because they are junction geometry, not approaches.

    Returns ``{edge_id: {"mean": float, "max": float}}``. `effective_len_m`
    must be positive: zero would silently produce infinite queues.
    """
    if effective_len_m <= 0:
        raise ValueError(
            f"effective_len_m must be positive, got {effective_len_m!r}; it "
            "converts queue metres to vehicles"
        )

    totals: dict[str, float] = defaultdict(float)
    peaks: dict[str, float] = defaultdict(float)
    timesteps = 0

    for data in _root(path).findall("data"):
        if _float_attr(data, "timestep") < warmup_s:
            continue
        timesteps += 1

        vehicles_per_edge: dict[str, float] = defaultdict(float)
        for lane in data.findall("lanes/lane"):
            lane_id = lane.get("id") or ""
            if lane_id.startswith(":"):
                continue
            edge_id = lane_id.rsplit("_", 1)[0]
            vehicles_per_edge[edge_id] += (
                _float_attr(lane, "queueing_length") / effective_len_m
            )

        for edge_id, vehicles in vehicles_per_edge.items():
            totals[edge_id] += vehicles
            peaks[edge_id] = max(peaks[edge_id], vehicles)

    return {
        edge_id: {
            "mean": totals[edge_id] / timesteps if timesteps else 0.0,
            "max": peaks[edge_id],
        }
        for edge_id in totals
    }


def parse_stats(path) -> dict:
    """Read run-wide counters from `stats.xml`.

    Fields cross-check the other outputs: ``inserted`` minus ``running``
    should match the tripinfo count, and teleports/collisions come from SUMO's
    own totals (AGENTS.md §13 requires both to be checked every run).
    `meanWaitingTime` is SUMO's ``vehicleTripStatistics/@waitingTime``, in
    seconds per vehicle.
    """
    root = _root(path)
    vehicles = root.find("vehicles")
    teleports = root.find("teleports")
    safety = root.find("safety")
    trip_statistics = root.find("vehicleTripStatistics")
    if vehicles is None or teleports is None or safety is None or trip_statistics is None:
        raise ValueError(
            f"{Path(path)} is missing one of the required statistics sections "
            "(vehicles, teleports, safety, vehicleTripStatistics)"
        )
    return {
        "inserted": _int_attr(vehicles, "inserted"),
        "running": _int_attr(vehicles, "running"),
        "teleports": _int_attr(teleports, "total"),
        "collisions": _int_attr(safety, "collisions"),
        "meanWaitingTime": _float_attr(trip_statistics, "waitingTime"),
    }


def summarize(
    net_path,
    junction_id: str,
    out_paths: dict,
    warmup_s: float,
    eval_s: float,
    end_s: float,
    *,
    kept_edges: set[str] | None = None,
    approach_names: dict[str, str] | None = None,
) -> dict:
    """Combine the four outputs into the per-approach metrics dict.

    `out_paths` is the ``paths`` mapping from `app.sim.run.SimOutput` (keys
    "tripinfo", "queue", "vehroute", "stats"). Only vehicles that departed at or
    after `warmup_s` count. Throughput uses `eval_s`, the length of the
    evaluated slice, and `end_s` must cover ``warmup_s + eval_s`` — otherwise
    the caller is asking for metrics from time the run never simulated.

    Delay is attributed per ``(approach label, turn)`` (from the vehicle's first
    edge and its full movement) and then per approach. ``avg_delay_per_approach``
    only lists approaches that actually completed a trip in the window; a
    missing approach means no data, not zero delay. Queue keys, by contrast,
    cover every approach: an approach absent from the queue output genuinely
    never queued, which is a measured zero.

    ``max_queue_veh`` is the peak queue on any single approach (from
    `parse_queue`'s per-edge ``max``); ``avg_queue_veh`` averages the per
    approach means.

    `kept_edges` is the curated intersection's kept edge set (Task C.3). When
    given, only those approaches are reported and averaged, so an arm a human
    excluded has no metric at all (not even a measured zero that would dilute
    the averages). ``None`` reports every approach, unchanged.

    `approach_names` maps an edge id to the token the human curated it under
    (``curation.arm_token_map``). When given, that token keys the per-approach
    dicts and the movement attribution, so metrics line up with demand rows and
    GEH observed counts; ``None`` keeps the compass-label/edge-id behaviour.
    """
    if eval_s <= 0:
        raise ValueError(f"eval_s must be positive, got {eval_s!r}")
    if float(warmup_s) + float(eval_s) > float(end_s) + 1e-9:
        raise ValueError(
            f"metrics window {warmup_s!r}+{eval_s!r} s extends past the simulated "
            f"end {end_s!r} s; shorten the window or simulate longer"
        )

    net = load_net(net_path)
    approaches, _warnings = junction_approaches_tolerant(
        net, junction_id, fallback_to_edge_id=True
    )
    if kept_edges is not None:
        approaches = [
            approach for approach in approaches if approach.edge_id in kept_edges
        ]
    names = approach_names or {}
    label_by_edge = {
        approach.edge_id: (
            names.get(approach.edge_id)
            or approach.label
            or approach.edge_id
        )
        for approach in approaches
    }

    trips = _tripinfo_elements(out_paths["tripinfo"], warmup_s)
    time_loss_by_vehicle = {
        row.get("id"): _float_attr(row, "timeLoss") for row in trips if row.get("id")
    }
    edges_by_vehicle = _vehroute_edges(out_paths["vehroute"], warmup_s)

    # (approach label, turn) -> per-vehicle time losses in seconds.
    by_movement: dict[tuple[str, str], list[float]] = defaultdict(list)
    for vehicle_id, time_loss in time_loss_by_vehicle.items():
        edges = edges_by_vehicle.get(vehicle_id)
        if edges is None:
            continue
        first_edge, last_edge = edges
        label = label_by_edge.get(first_edge)
        if label is None:
            continue
        turn = classify_turn(net, net.getEdge(first_edge), net.getEdge(last_edge))
        by_movement[(label, turn)].append(time_loss)

    # Vehicle-weighted approach mean: flatten the movement lists so a busy
    # movement counts once per vehicle, not once per movement.
    avg_delay_per_approach: dict[str, float] = {}
    for approach in approaches:
        label = label_by_edge[approach.edge_id]
        values = [
            time_loss
            for (movement_label, _turn), movement_values in by_movement.items()
            if movement_label == label
            for time_loss in movement_values
        ]
        if values:
            avg_delay_per_approach[label] = _mean(values)

    queue = parse_queue(
        out_paths["queue"], warmup_s, config.EFFECTIVE_VEHICLE_LENGTH_M
    )
    queue_per_approach: dict[str, float] = {}
    peak_per_approach: list[float] = []
    for approach in approaches:
        entry = queue.get(approach.edge_id, {"mean": 0.0, "max": 0.0})
        queue_per_approach[label_by_edge[approach.edge_id]] = entry["mean"]
        peak_per_approach.append(entry["max"])

    stats = parse_stats(out_paths["stats"])
    completed = len(trips)

    return {
        "avg_delay_s": _mean(time_loss_by_vehicle.values()),
        "avg_delay_per_approach": avg_delay_per_approach,
        "avg_queue_veh": _mean(queue_per_approach.values()),
        "max_queue_veh": max(peak_per_approach, default=0.0),
        "queue_per_approach": queue_per_approach,
        "throughput_vph": completed * _SECONDS_PER_HOUR / eval_s,
        "inserted": stats["inserted"],
        "completed": completed,
        "teleports": stats["teleports"],
        "collisions": stats["collisions"],
    }
