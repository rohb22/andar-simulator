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

Task 2.4 adds :func:`build_period_flows`: the same writer, fed with one
*aggregated* row per movement and averaged over the bins a time-of-day period
actually covers, so a run simulates the period's average rate over a capped
warm-up + evaluation window instead of a single count bin.
"""

import csv
import re
from pathlib import Path
from xml.etree import ElementTree

from app.demand.csv_parse import CountsRow
from app.demand.store import period_for_bin
from app.sim.network import (
    Movement,
    junction_approaches_tolerant,
    junction_movements,
)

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


# SUMO rejects XML ids containing anything but these characters, so user-named
# arms ("Charoen Rat Road") must be slugged before they reach a flow id. Display
# names stay untouched; only ids are sanitized.
_SUMO_ID_UNSAFE = re.compile(r"[^A-Za-z0-9_.-]+")
_SUMO_ID_REPEATED_UNDERSCORE = re.compile(r"_{2,}")


def sanitize_sumo_id(raw: str) -> str:
    """Turn an arbitrary label into a SUMO-safe XML id.

    Characters outside ``[A-Za-z0-9_.-]`` become ``_``, runs of underscores
    collapse to one, and leading/trailing underscores are trimmed. The result is
    never empty (it falls back to ``"id"``). Uniqueness is not this function's
    job — callers append a counter when two labels slugify to the same id.
    """
    slug = _SUMO_ID_UNSAFE.sub("_", raw)
    slug = _SUMO_ID_REPEATED_UNDERSCORE.sub("_", slug).strip("_")
    return slug or "id"


def _unique_sumo_id(base: str, used: set[str]) -> str:
    """Return `base`, or ``base_2``, ``base_3``, ... if earlier ids took it."""
    unique = base
    counter = 2
    while unique in used:
        unique = f"{base}_{counter}"
        counter += 1
    used.add(unique)
    return unique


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
    *,
    movements: list[Movement] | None = None,
    approach_edges: dict[str, str] | None = None,
) -> Path:
    """Write one ``<flow>`` per counted movement to `out_path`; return the path.

    `rows` must come from `load_rows_naive` (seconds, not ``"HH:MM"``, and an
    integer ``count``). Volumes are scaled to the simulated interval: a count
    over its own time bin becomes a rate in vehicles per hour, which is then
    applied to ``end_s - begin_s``.

    Duplicate rows for the same movement (for example two time bins) are summed,
    so one movement still gets exactly one flow.

    `approach_edges` maps the approach token used in `rows` to its edge id, and
    `movements` restricts the usable exits to the curated movements (kept
    entering -> kept exiting edges). Both default to the whole junction
    (`junction_approaches_tolerant` / `junction_movements`; a diagonal arm is
    keyed by its edge id rather than refused), so existing callers are unchanged.
    """
    if approach_edges is None:
        tolerant, _warnings = junction_approaches_tolerant(
            net, junction_id, fallback_to_edge_id=True
        )
        approaches = {
            (approach.label or approach.edge_id): approach.edge_id
            for approach in tolerant
        }
    else:
        approaches = dict(approach_edges)

    # (approach edge, turn) -> every exit edge the network offers for it.
    if movements is None:
        movements = junction_movements(net, junction_id)

    token_by_edge: dict[str, str] = {}
    for token, edge_id in approaches.items():
        token_by_edge.setdefault(edge_id, token)
    valid_pairs = sorted(
        {
            f"{token_by_edge.get(movement.from_edge_id, movement.from_edge_id)}"
            f"/{movement.turn}"
            for movement in movements
        }
    )
    exits: dict[tuple[str, str], set[str]] = {}
    for movement in movements:
        exits.setdefault((movement.from_edge_id, movement.turn), set()).add(
            movement.to_edge_id
        )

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
    used_ids: set[str] = set()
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
                "id": _unique_sumo_id(
                    sanitize_sumo_id(f"f_{approach}_{turn}_{class_id}"), used_ids
                ),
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


def build_period_flows(
    net,
    junction_id: str,
    rows: list[CountsRow],
    period: tuple,
    warmup_s: int,
    eval_s: int,
    out_path: Path,
    approach_map: dict[str, str] = {},
    *,
    movements: list[Movement] | None = None,
    approach_edges: dict[str, str] | None = None,
) -> Path:
    """Write one period's average-rate flows to `out_path`; return the path.

    Task 2.4. `rows` are validated full-format :class:`CountsRow` objects, either
    uploaded directly (``full``) or produced by the Task 2.3 expansion — this
    function cannot tell the difference, and must not: real and expanded demand
    are handled identically.

    `period` is one ``config.PERIODS`` entry, ``(id, label, start, end)``. A row
    belongs to the period when :func:`app.demand.store.period_for_bin` says so
    (Task 2.2's >50 % rule), so rows of other periods are ignored here.

    Rate base: ``covered_seconds`` is the **union** duration of the bins actually
    assigned to the period — not the nominal window, and not the sum over rows
    (two approaches counted over the same hour cover one hour, not two). That is
    the honest average the counts support: a period covered by 07:00-08:00 only
    is averaged over 60 minutes even though its nominal window is two hours.
    ``night`` is the two pieces ``[22:00, 24:00)`` and ``[00:00, 06:00)``, so its
    bins simply do not overlap and their durations add up.

    Per ``(approach, turn, vehicle_class)`` group::

        rate   = sum(counts) * 3600 / covered_seconds        [veh/h]
        number = round(rate * (warmup_s + eval_s) / 3600)    [vehicles]

    and every flow spans ``begin=0 .. end=warmup_s + eval_s``: the same average
    rate runs through the warm-up as through the measured slice, so the network
    is loaded (and warmed up) with the period's own demand. Metrics are later
    filtered to ``depart >= warmup_s``, which is why the warm-up itself is not
    scored.

    `approach_map` maps the CSV's approach labels onto the network's approach
    labels (the reviewable mapping step of AGENTS.md §7) and is applied before
    the label lookup, for real and expanded rows alike.

    `approach_edges` / `movements` are the curated intersection's own token map
    and movement list (Task C.2). When given, the valid approaches are exactly
    the kept entering arms and the exits exactly the kept movements, so an
    excluded edge never receives a flow. Both default to ``None``, which keeps
    the whole-junction behavior for callers that have no curation (the CLI and
    the optimizer until Task C.3).

    The XML writer is Phase 1's :func:`build_flows` — not a copy of it. Each
    aggregated group becomes one synthetic naive row whose own window is
    ``(0, covered_seconds)`` with ``count`` = the group's total, so
    ``build_flows`` computes exactly ``total * 3600 / covered_seconds`` as the
    rate and ``round(rate * (end - begin) / 3600)`` as ``number``. That keeps one
    implementation of the rate arithmetic and of the approach/turn geometry
    checks.
    """
    period_id = period[0]
    assigned = [
        row
        for row in rows
        if period_for_bin(row.time_start_s, row.time_end_s) == period_id
    ]
    if not assigned:
        # Refuse rather than write an empty routes file: a silent zero-demand run
        # would report perfect conditions for a period nobody counted (AGENTS §7).
        raise FlowBuildError(
            f"no counts rows belong to period {period_id!r} ({period[1]} "
            f"{period[2]}-{period[3]}); provide counts for this period — it is not "
            "invented here"
        )

    # A mislabelled row must fail with the mapping hint, not with the generic
    # "unknown approach" from build_flows (which cannot know about approach_map).
    if approach_edges is None:
        tolerant, _warnings = junction_approaches_tolerant(
            net, junction_id, fallback_to_edge_id=True
        )
        valid_labels = [approach.label or approach.edge_id for approach in tolerant]
    else:
        valid_labels = list(approach_edges)
    totals: dict[tuple[str, str, str], int] = {}
    for row in assigned:
        if row.approach is None or row.turn is None:
            raise FlowBuildError(
                f"counts row for {row.time_start_s}-{row.time_end_s} s has no "
                f"approach ({row.approach!r}) or turn ({row.turn!r}); expand simple "
                "counts (Task 2.3) before building period flows"
            )
        label = approach_map.get(row.approach, row.approach)
        if label not in valid_labels:
            raise FlowBuildError(
                f"unknown approach {label!r} after applying the approach mapping "
                f"(CSV label {row.approach!r}); valid approaches at junction "
                f"{junction_id!r} are: {', '.join(valid_labels)}. Map the CSV's "
                "approach labels to these in the approach mapping step and retry"
            )
        key = (label, row.turn, row.vehicle_class)
        totals[key] = totals.get(key, 0) + row.count

    covered_seconds = _covered_seconds(assigned)
    # Synthetic naive-format rows: one per movement, over the period's actual
    # coverage, carrying the group total. build_flows then does the rate math.
    aggregated = [
        {
            "approach": approach,
            "turn": turn,
            "vehicle_class": class_id,
            "time_start": 0,
            "time_end": covered_seconds,
            "count": total,
        }
        for (approach, turn, class_id), total in sorted(totals.items())
    ]
    return build_flows(
        net,
        junction_id,
        aggregated,
        out_path,
        begin_s=0,
        end_s=warmup_s + eval_s,
        movements=movements,
        approach_edges=approach_edges,
    )


def _covered_seconds(rows: list[CountsRow]) -> int:
    """Union duration of the distinct time bins in `rows`, in seconds.

    Duplicate windows (the same hour counted per approach) count once — the
    coverage of the period is wall-clock time, not row count. Overlapping or
    adjacent windows are merged for the same reason. Bins cannot cross midnight
    (the parser caps ``time_end`` at ``24:00``), so the ``night`` period's two
    pieces are simply two separate bins.
    """
    merged: list[list[int]] = []
    for start, end in sorted({(row.time_start_s, row.time_end_s) for row in rows}):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return sum(end - start for start, end in merged)
