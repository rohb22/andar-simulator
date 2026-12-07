"""Expand simple counts into full-format rows with labeled assumptions (Task 2.3).

Why this module exists: the real ANDAR data is expected to arrive as a total
vehicle count per time bin, possibly per approach (reality note at the top of
``docs/tasks/phase-2.md``). The rest of the pipeline (flows, Webster, the
optimizer) consumes AGENTS.md §7 full-format movements. This module bridges the
two, and its single rule is honesty: **every dimension it infers is emitted in
an ``Assumption`` object**, carried with the result so the UI and the printed
plan can show it (AGENTS.md §7: defaults are allowed only when labeled).

What is inferred, in order:

1. ``counts_unit`` — when counts are veh/h rather than vehicles per bin, each
   row is converted first (``round(count * bin_seconds / 3600)``). The default
   ``"vehicles"`` needs no assumption (decision D12).
2. ``approach_split`` — ``simple_intersection`` totals have no approach, so each
   bin is split evenly across ``available_approaches``. Not editable: the user
   has no per-approach data to tune.
3. ``turn_split`` — neither simple format has turns, so every per-approach,
   per-bin count is split by ``config.ASSUMED_TURN_SPLIT`` (or the caller's
   override). Editable: the split is a guess the user may correct.
4. ``class_all_car`` / ``class_mix`` — classes are assumed too. The default is
   "everything is a car", because a PH mix would otherwise be invented silently
   (``config.ASSUME_PH_MIX_DEFAULT = False``). Opting in splits the counts with
   ``config.PH_MIX_GUESS`` and reports that mix as a GUESS.

Exact arithmetic: every split uses :func:`largest_remainder`, so the vehicles
are conserved exactly — the expanded rows always sum to the uploaded counts.
No demand is created or destroyed. Zero-count outcomes are dropped (a class
with 0 vehicles in a bin is simply absent from the data); the total is
unaffected.

Generated rows are valid full-format :class:`CountsRow` objects (``turn`` in
``L``/``T``/``R``, a class id, the original time window, ``intersection_id``
``None`` because the simple schemas do not carry one), so downstream code
treats real and expanded data identically. Full-format input passes straight
through untouched.
"""

from dataclasses import dataclass, replace
from fractions import Fraction

from app.config import ASSUME_PH_MIX_DEFAULT, ASSUMED_TURN_SPLIT, PH_MIX_GUESS
from app.demand.csv_parse import CountsResult, CountsRow

# Unit conversions, not model parameters (same convention as csv_parse.py).
_SECONDS_PER_HOUR = 3600

# The exact set of assumption kinds Task 2.3 allows; the UI switches on these.
ASSUMPTION_KINDS = (
    "class_all_car",
    "class_mix",
    "turn_split",
    "approach_split",
    "counts_unit",
)

# Accepted ``counts_unit`` values: vehicles per bin, or vehicles per hour.
VALID_UNITS = ("vehicles", "vph")

# Turn ids from AGENTS.md §7, in canonical order.
VALID_TURNS = ("L", "T", "R")

_SUPPORTED_FORMATS = ("full", "simple_approach", "simple_intersection")


@dataclass
class Assumption:
    """One dimension inferred while expanding; ``kind`` is a switch in the UI.

    ``values`` holds the numbers actually used (the split or mix), so the
    demand page can show them and let the user override the editable ones.
    ``editable=False`` marks an inference the user has no data to correct
    (e.g. splitting a total across approaches when no approach breakdown was
    uploaded).
    """

    kind: str
    detail: str
    editable: bool
    values: dict[str, float] | None = None


@dataclass
class ExpandedCounts:
    """Full-format rows plus the list of assumptions that produced them."""

    rows: list[CountsRow]
    assumptions: list[Assumption]
    format: str


def largest_remainder(total: int, weights: dict[str, float]) -> dict[str, int]:
    """Allocate ``total`` whole vehicles across ``weights`` so the parts sum exactly.

    Each quota is ``total * weight / sum(weights)`` (weights need not sum to
    1 — they are normalised), everyone gets the floor, and the leftovers go one
    each to the largest fractional remainders.

    **Tie rule (deterministic):** equal fractional remainders are broken by the
    key's position in ``weights`` — the earlier key wins. So
    ``largest_remainder(1, {"a": 0.5, "b": 0.5})`` is always ``{"a": 1,
    "b": 0}``: "a" was declared first. Insertion order, never hash order, so
    the result is reproducible run to run.

    Weights are parsed as exact decimals (``Fraction(str(weight))``), so
    ``0.70`` is exactly 7/10 and a quota that should be 210.0 is not floored to
    209 by binary floating point.

    Raises ``ValueError`` for a negative total or negative weight, and for a
    positive total with no positive weight to give it to.
    """
    if total < 0:
        raise ValueError(f"total must be a non-negative vehicle count, got {total}")
    keys = list(weights)
    if total == 0:
        return {key: 0 for key in keys}

    exact: dict[str, Fraction] = {}
    for key, weight in weights.items():
        if weight < 0:
            raise ValueError(f"weight for {key!r} must be non-negative, got {weight}")
        exact[key] = Fraction(str(weight))

    total_weight = sum(exact.values(), Fraction(0))
    if total_weight <= 0:
        raise ValueError(
            f"cannot allocate {total} vehicles across zero total weight: {weights}"
        )

    quotas = {key: Fraction(total) * weight / total_weight for key, weight in exact.items()}
    parts = {key: quota.numerator // quota.denominator for key, quota in quotas.items()}
    leftover = total - sum(parts.values())

    # Descending remainder, then declaration order — the documented tie rule.
    position = {key: index for index, key in enumerate(keys)}
    order = sorted(
        keys,
        key=lambda key: (-(quotas[key] - parts[key]), position[key]),
    )
    for key in order[:leftover]:
        parts[key] += 1
    return parts


def expand_counts(
    counts: CountsResult,
    available_approaches: list[str],
    turn_split: dict[str, float] | None = None,
    assume_ph_mix: bool | None = None,
    counts_unit: str = "vehicles",
) -> ExpandedCounts:
    """Turn ``counts`` into full-format rows, labeling every inferred dimension.

    ``available_approaches`` is the junction's approach labels (e.g. from
    ``junction_approaches``); it is only used — and only required — for
    ``simple_intersection`` totals, where the order given decides who gets the
    leftovers of an uneven split.

    ``turn_split`` overrides ``config.ASSUMED_TURN_SPLIT`` for this call;
    ``assume_ph_mix`` overrides ``config.ASSUME_PH_MIX_DEFAULT``.
    ``counts_unit`` is ``"vehicles"`` (default) or ``"vph"``.
    """
    if not counts.ok:
        raise ValueError("counts failed validation; fix the upload before expanding")
    if counts.format not in _SUPPORTED_FORMATS:
        raise ValueError(
            f"unsupported counts format {counts.format!r}; expected one of "
            + ", ".join(_SUPPORTED_FORMATS)
        )
    if counts_unit not in VALID_UNITS:
        raise ValueError(
            f"counts_unit must be one of {', '.join(VALID_UNITS)}, got {counts_unit!r}"
        )

    split = dict(ASSUMED_TURN_SPLIT if turn_split is None else _check_turn_split(turn_split))
    if assume_ph_mix is None:
        assume_ph_mix = ASSUME_PH_MIX_DEFAULT

    fmt = counts.format
    assumptions: list[Assumption] = []

    # 1. Units first: every later split must operate on vehicles per bin.
    if counts_unit == "vph":
        rows = [_vehicles_in_bin(row) for row in counts.rows]
        assumptions.append(
            Assumption(
                "counts_unit",
                "counts given as veh/h — converted to vehicles per bin",
                editable=True,
                values={"unit": "vph"},
            )
        )
    else:
        rows = list(counts.rows)

    # 2. Full-format data needs nothing inferred; pass it through as-is.
    if fmt == "full":
        return ExpandedCounts(rows=rows, assumptions=assumptions, format=fmt)

    # 3. simple_intersection: each bin is a total with no approach label.
    if fmt == "simple_intersection":
        approaches = _check_approaches(available_approaches)
        per_approach: list[tuple[str, CountsRow, int]] = []
        for row in rows:
            share = largest_remainder(row.count, {name: 1.0 for name in approaches})
            for name in approaches:
                per_approach.append((name, row, share[name]))
        assumptions.append(
            Assumption(
                "approach_split",
                "no approach column in data — totals split evenly across approaches",
                editable=False,
                values=None,
            )
        )
    else:
        # simple_approach: rows already name their approach.
        per_approach = []
        for row in rows:
            if not row.approach:
                raise ValueError(
                    "simple_approach row has no approach label; re-upload the "
                    "counts with an approach column (AGENTS §7)"
                )
            per_approach.append((row.approach, row, row.count))

    # 4. Neither simple format has a turn breakdown.
    assumptions.append(
        Assumption(
            "turn_split",
            "no turn breakdown in data — assumed split",
            editable=True,
            values=dict(split),
        )
    )

    # 5. Neither simple format has a class breakdown.
    if assume_ph_mix:
        mix = dict(PH_MIX_GUESS)
        assumptions.append(
            Assumption(
                "class_mix",
                "counts split into an assumed PH vehicle mix (GUESS — pending citation)",
                editable=True,
                values=mix,
            )
        )
    else:
        mix = None
        assumptions.append(
            Assumption(
                "class_all_car",
                "no class breakdown in data — all counted vehicles simulated as 'car'",
                editable=False,
                values=None,
            )
        )

    expanded: list[CountsRow] = []
    for approach, source, count in per_approach:
        for turn, turn_count in largest_remainder(count, split).items():
            if turn_count <= 0:
                continue  # no demand on this movement; the total is unaffected
            if mix is not None:
                for vehicle_class, class_count in largest_remainder(turn_count, mix).items():
                    if class_count <= 0:
                        continue
                    expanded.append(
                        CountsRow(
                            None,
                            approach,
                            turn,
                            source.time_start_s,
                            source.time_end_s,
                            vehicle_class,
                            class_count,
                        )
                    )
            else:
                expanded.append(
                    CountsRow(
                        None,
                        approach,
                        turn,
                        source.time_start_s,
                        source.time_end_s,
                        "car",
                        turn_count,
                    )
                )

    return ExpandedCounts(rows=expanded, assumptions=assumptions, format=fmt)


def _vehicles_in_bin(row: CountsRow) -> CountsRow:
    """Convert one veh/h row to vehicles in its own bin.

    ``round(300 * 900 / 3600) == round(75.0) == 75`` for a 15-minute bin counted
    at 300 veh/h. Each row uses its own window length, so mixed bin sizes in one
    upload stay honest.
    """
    bin_seconds = row.time_end_s - row.time_start_s
    return replace(row, count=round(row.count * bin_seconds / _SECONDS_PER_HOUR))


def _check_turn_split(turn_split: dict[str, float]) -> dict[str, float]:
    """Validate a caller-supplied split before it can silently lose vehicles."""
    if not turn_split:
        raise ValueError("turn_split must name at least one of L, T, R")
    unknown = sorted(set(turn_split) - set(VALID_TURNS))
    if unknown:
        raise ValueError(
            "turn_split has unknown turn(s) "
            + ", ".join(repr(turn) for turn in unknown)
            + "; valid turns are L, T, R"
        )
    negative = sorted(turn for turn, weight in turn_split.items() if weight < 0)
    if negative:
        raise ValueError(
            "turn_split weights must be non-negative; negative for "
            + ", ".join(negative)
        )
    if sum(turn_split.values()) <= 0:
        raise ValueError("turn_split weights must have a positive total")
    return turn_split


def _check_approaches(available_approaches: list[str]) -> list[str]:
    """De-duplicate approach labels, preserving the caller's order."""
    approaches: list[str] = []
    for name in available_approaches:
        label = (name or "").strip()
        if not label:
            raise ValueError("available_approaches contains an empty label")
        if label not in approaches:
            approaches.append(label)
    if not approaches:
        raise ValueError(
            "simple_intersection counts need at least one available approach to "
            "split the totals across (pass the junction's approach labels)"
        )
    return approaches
