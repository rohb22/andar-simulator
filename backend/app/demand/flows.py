"""Turn traffic-count rows into a SUMO routes file, one flow per counted movement.

Scope is docs/tasks/phase-1.md Task 1.6: the CSV loader only has to handle
*well-formed* rows. Strict validation (missing columns, negative counts,
overlapping time bins, unknown vehicle classes) is Phase 2 Task 2.1 and is
deliberately absent here.

Each counted ``(approach, turn, vehicle_class)`` group becomes exactly one SUMO
``<flow>`` with an embedded two-edge ``<route>``: the approach edge and the exit
edge resolved from the network geometry (Task 1.5). Embedding the route keeps
every vehicle on the exact counted approach -> turn -> exit path instead of
letting SUMO route it wherever the shortest path goes. SUMO then spreads
``number`` vehicles evenly over the flow interval, so the simulated volume
reproduces the counted volume.
"""

import csv
from pathlib import Path
from xml.etree import ElementTree

from app.sim.network import junction_approaches, turn_pairs

# Unit conversions, not model parameters: these convert the CSV's
# "vehicles per time bin" into SUMO's "vehicles per hour" and back.
_SECONDS_PER_HOUR = 3600
_SECONDS_PER_MINUTE = 60


class FlowBuildError(Exception):
    """A demand row cannot be turned into a flow on this network.

    `message` always names the problem and the valid options, so the Phase 3 API
    can hand it to the user unchanged instead of a generic 500.
    """

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _hhmm_to_seconds(value: str) -> int:
    """Convert ``"HH:MM"`` (time of day) to seconds since midnight."""
    hours, minutes = value.strip().split(":")
    return int(hours) * _SECONDS_PER_HOUR + int(minutes) * _SECONDS_PER_MINUTE


def load_rows_naive(csv_path) -> list[dict]:
    """Read demand rows, converting ``count`` and the two time columns.

    Naive by design (Task 1.6): every row is assumed to have the documented
    columns, so a malformed file fails with an ordinary Python error instead of
    a user-facing message. Phase 2 Task 2.1 adds the real validation.
    """
    with open(csv_path, encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))

    for row in rows:
        row["count"] = int(row["count"])
        row["time_start"] = _hhmm_to_seconds(row["time_start"])
        row["time_end"] = _hhmm_to_seconds(row["time_end"])
    return rows


def build_flows(
    net,
    junction_id: str,
    rows: list[dict],
    out_path,
    begin_s: int = 0,
    end_s: int = _SECONDS_PER_HOUR,
) -> Path:
    """Write one ``<flow>`` per counted movement to `out_path`; return the path.

    `rows` must come from `load_rows_naive` (seconds, not ``"HH:MM"``, and an
    integer ``count``). Volumes are scaled to the simulated interval: a count
    over its own time bin becomes a rate in vehicles per hour, which is then
    applied to ``end_s - begin_s``.

    Duplicate rows for the same movement (for example two time bins) are summed,
    so one movement still gets exactly one flow.
    """
    approaches = {
        approach.label: approach.edge_id
        for approach in junction_approaches(net, junction_id)
    }
    pairs = turn_pairs(net, junction_id)
    valid_pairs = sorted({f"{pair.from_label}/{pair.turn}" for pair in pairs})

    # (approach edge, turn) -> every exit edge the network offers for it.
    exits: dict[tuple[str, str], set[str]] = {}
    for pair in pairs:
        exits.setdefault((pair.from_edge_id, pair.turn), set()).add(pair.to_edge_id)

    # (approach label, turn, vehicle class) -> summed rate in vehicles per hour.
    rates: dict[tuple[str, str, str], float] = {}
    for row in rows:
        bin_s = row["time_end"] - row["time_start"]
        if bin_s <= 0:
            raise FlowBuildError(
                f"row for approach {row['approach']!r} turn {row['turn']!r} has "
                f"time_start {row['time_start']} >= time_end {row['time_end']}; "
                "every time bin must end after it starts"
            )
        key = (row["approach"], row["turn"], row["vehicle_class"])
        rates[key] = rates.get(key, 0.0) + row["count"] * _SECONDS_PER_HOUR / bin_s

    root = ElementTree.Element("routes")
    # Sorted only to make the output file stable between runs.
    for approach, turn, class_id in sorted(rates):
        in_edge = approaches.get(approach)
        if in_edge is None:
            raise FlowBuildError(
                f"unknown approach {approach!r} in demand rows; valid approaches "
                f"are: {', '.join(approaches)}"
            )

        exits_for_turn = exits.get((in_edge, turn), set())
        if not exits_for_turn:
            raise FlowBuildError(
                f"approach {approach!r} has no {turn!r} movement at junction "
                f"{junction_id!r}; valid (approach/turn) pairs are: "
                f"{', '.join(valid_pairs)}"
            )
        if len(exits_for_turn) > 1:
            raise FlowBuildError(
                f"approach {approach!r} has several {turn!r} exits at junction "
                f"{junction_id!r} ({', '.join(sorted(exits_for_turn))}); the demand "
                "CSV cannot say which exit is meant — report this network to a human"
            )
        out_edge = next(iter(exits_for_turn))

        number = round(rates[(approach, turn, class_id)] * (end_s - begin_s) / _SECONDS_PER_HOUR)
        flow = ElementTree.SubElement(
            root,
            "flow",
            {
                "id": f"f_{approach}_{turn}_{class_id}",
                "type": class_id,
                "begin": str(begin_s),
                "end": str(end_s),
                "number": str(number),
            },
        )
        ElementTree.SubElement(flow, "route", {"edges": f"{in_edge} {out_edge}"})

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ElementTree.ElementTree(root).write(out_path, encoding="utf-8", xml_declaration=True)
    return out_path
