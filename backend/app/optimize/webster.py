"""Webster two-phase baseline (docs/tasks/phase-2.md Task 2.6).

Given measured demand in PCU/h per approach and the lane count per approach,
this module computes a two-phase (North-South vs East-West) fixed-time plan:

* the flow ratios ``y = q / (lanes * saturation_flow)`` per street, summed into
  the intersection flow ratio ``Y``;
* lost time ``L`` = two clearance intervals (yellow + all-red), because a
  two-phase plan interchanges twice per cycle;
* the Webster optimum cycle ``C = (1.5 L + 5) / (1 - Y)``, clamped to
  ``[MIN_CYCLE_S, MAX_CYCLE_S]``; or an **operator-fixed** cycle, which is used
  as given and never recomputed (ANDAR operators often fix the cycle at the
  junction and only need the split), marked ``cycle_source="operator"``;
* the green split proportional to the street flow ratios, with a minimum-green
  floor applied to both phases (the other side is recomputed so the cycle stays
  consistent with the requested ``C``).

Model assumptions (the tasks that own each number record them in
``docs/assumptions.md``):

* Two phases only; left turns are ``"permitted"`` — they clear inside the
  through green and yield to opposing traffic (no protected left phase). That
  is the only plan shape Task 2.6 asks for.
* Saturation flow and PCU weights come from ``app.vehicle_params`` and are still
  GUESS values, so Webster output is an *estimate* until those are cited.
* ``lanes_by_approach`` is the full approach width (left + through + right
  lanes) and every lane is assumed to discharge at the saturation flow — no
  lane-use penalties.

A saturated intersection (``Y`` at or above the limit below) raises
``WebsterUnsatError``: the caller (optimizer, Task 2.13) clamps the cycle to
``MAX_CYCLE_S`` and reports ``saturated: true``. This module never invents a
plan for demand it cannot serve.
"""

from dataclasses import dataclass

from app.vehicle_params import PCU, SATURATION_FLOW_VPH_PER_LANE

# Unit conversion, not a model parameter (same convention as flows.py).
_SECONDS_PER_HOUR = 3600

# Webster's practical upper bound on the intersection flow ratio when the cycle
# is computed: above it the delay curve has no useful minimum. Not a tuning
# parameter — it is part of the Task 2.6 formula, so it lives here rather than in
# config.py (which owns the physical/model parameters).
FREE_CYCLE_MAX_Y = 0.97
# With an operator-set cycle the absolute limit is Y = 1.0: at or above it demand
# exceeds capacity and no green split can clear the queue.
FIXED_CYCLE_MAX_Y = 1.0

# The two-phase street groups: a phase serves both opposing approaches together.
NS_APPROACHES = ("N", "S")
EW_APPROACHES = ("E", "W")


class WebsterUnsatError(Exception):
    """Demand cannot be served by a two-phase plan (see the module docstring)."""


@dataclass
class TimingPhase:
    """One green phase: ``street`` holds green for ``green_s`` seconds."""

    street: str
    green_s: int
    # Both streets keep permissive left turns during their own green; a
    # two-phase plan has no protected left phase.
    left_turns: str = "permitted"


@dataclass
class TimingPlan:
    """A two-phase fixed-time plan; the `docs/api.md` ``TimingPlan`` schema.

    ``cycle_source`` is ``"webster"`` when the cycle came from the formula and
    ``"operator"`` when a human fixed it and only the split was computed. Later
    tasks (candidates, TLS writer, plan text) import this class from here.
    """

    cycle_s: int
    cycle_source: str
    yellow_s: float
    all_red_s: float
    phases: list[TimingPhase]
    min_green_s: int
    max_cycle_s: int


def pcu_rates_by_approach(rows, covered_seconds: float) -> dict[str, float]:
    """Sum rows into a PCU/h rate per approach label.

    ``rows`` are full-format `CountsRow`s (real full data or Task 2.3-expanded
    simple data — both look the same). Every turn and class of an approach is
    summed, each class weighted by ``PCU``, then scaled from the counted window
    to an hourly rate using the *actual* covered seconds:

        rate = sum(count * PCU[class]) * 3600 / covered_seconds

    ``approach=None`` cannot be attributed to an approach and is an error, not a
    silent drop (AGENTS §7: no invented demand).
    """
    if covered_seconds <= 0:
        raise ValueError(
            f"covered_seconds must be positive, got {covered_seconds!r}"
        )

    pcu_by_approach: dict[str, float] = {}
    for row in rows:
        if row.approach is None:
            raise ValueError(
                "a count row has no approach label — cannot compute a "
                "per-approach PCU rate (map/split the counts first)"
            )
        weight = PCU[row.vehicle_class]
        pcu_by_approach[row.approach] = (
            pcu_by_approach.get(row.approach, 0.0) + row.count * weight
        )

    return {
        label: pcu * _SECONDS_PER_HOUR / covered_seconds
        for label, pcu in pcu_by_approach.items()
    }


def _street_flow_ratio(
    pcu_by_approach: dict[str, float],
    lanes_by_approach: dict[str, int],
    approaches: tuple[str, str],
) -> float:
    """Flow ratio of one street: the busier approach's demand over its capacity.

    The heavier approach governs the phase (both get the same green), and
    ``q / (lanes * saturation_flow)`` is already the PCU flow divided by lane
    capacity. A missing approach counts as 0; a missing lane count counts as 0
    too, unless that approach carries demand — then there is no way to compute a
    capacity and this raises instead of guessing (AGENTS §7).
    """
    busiest = 0.0
    for approach in approaches:
        pcu = float(pcu_by_approach.get(approach) or 0.0)
        lanes = float(lanes_by_approach.get(approach) or 0)
        if lanes <= 0:
            if pcu > 0:
                raise ValueError(
                    f"approach {approach!r} carries {pcu:.0f} PCU/h but has no "
                    "lane count — cannot compute its flow ratio"
                )
            continue
        busiest = max(busiest, pcu / lanes)
    return busiest / SATURATION_FLOW_VPH_PER_LANE


def webster_two_phase(
    pcu_by_approach: dict[str, float],
    lanes_by_approach: dict[str, int],
    cfg,
    fixed_cycle_s: int | None = None,
) -> TimingPlan:
    """Compute the two-phase cycle and green split.

    ``cfg`` is the ``app.config`` module (or a stand-in exposing ``YELLOW_S``,
    ``ALL_RED_S``, ``MIN_GREEN_S``, ``MIN_CYCLE_S`` and ``MAX_CYCLE_S``), so
    tests can exercise constraint edges without touching the real config.

    ``fixed_cycle_s`` models the ANDAR field workflow: a human set the cycle, the
    tool only splits it. The Webster formula is then skipped entirely and the
    result is marked ``cycle_source="operator"``.

    Raises ``WebsterUnsatError`` when the demand is saturated or (for an
    operator cycle inside the allowed range) too short to fit two minimum greens
    plus clearance. An operator cycle outside
    ``[MIN_CYCLE_S, MAX_CYCLE_S]`` is a caller error, not a demand condition, so
    it raises ``ValueError``.
    """
    y_ns = _street_flow_ratio(pcu_by_approach, lanes_by_approach, NS_APPROACHES)
    y_ew = _street_flow_ratio(pcu_by_approach, lanes_by_approach, EW_APPROACHES)
    # Y = y_NS + y_EW: the share of a cycle the two phases would need at
    # saturation. Y >= 1 means demand exceeds capacity outright.
    flow_ratio = y_ns + y_ew

    if fixed_cycle_s is None:
        if flow_ratio >= FREE_CYCLE_MAX_Y:
            raise WebsterUnsatError(
                f"total flow ratio Y = {flow_ratio:.3f} is at or above "
                f"{FREE_CYCLE_MAX_Y}: the intersection is saturated, so a "
                "free-cycle Webster plan cannot serve this demand (clamp the "
                "cycle to MAX_CYCLE_S and report it as saturated)"
            )
    elif flow_ratio >= FIXED_CYCLE_MAX_Y:
        raise WebsterUnsatError(
            f"total flow ratio Y = {flow_ratio:.3f} is at or above "
            f"{FIXED_CYCLE_MAX_Y}: demand exceeds capacity, so no green split "
            f"of a {fixed_cycle_s} s cycle can clear it"
        )

    # Lost time per cycle: two interchanges, each yellow + all-red.
    lost_s = 2 * (cfg.YELLOW_S + cfg.ALL_RED_S)
    # Whole seconds, so the returned greens always add back up to the cycle.
    lost_int = int(round(lost_s))

    if fixed_cycle_s is None:
        # Webster: C = (1.5 L + 5) / (1 - Y), clamped to the allowed range.
        raw_cycle = (1.5 * lost_s + 5) / (1 - flow_ratio)
        cycle_s = int(
            round(min(max(raw_cycle, cfg.MIN_CYCLE_S), cfg.MAX_CYCLE_S))
        )
        cycle_source = "webster"
    else:
        if not (cfg.MIN_CYCLE_S <= fixed_cycle_s <= cfg.MAX_CYCLE_S):
            raise ValueError(
                f"operator cycle {fixed_cycle_s} s is outside the allowed "
                f"range {cfg.MIN_CYCLE_S}-{cfg.MAX_CYCLE_S} s"
            )
        cycle_s = int(fixed_cycle_s)
        cycle_source = "operator"

    min_green = int(cfg.MIN_GREEN_S)
    green_total = cycle_s - lost_int
    if green_total < 2 * min_green:
        raise WebsterUnsatError(
            f"cycle {cycle_s} s is too short for two minimum greens plus "
            f"clearance (needs at least {2 * min_green + lost_int} s)"
        )
    if flow_ratio <= 0:
        raise ValueError(
            "total flow ratio Y is 0: no demand on N/S/E/W, nothing to split"
        )

    # Split the available green in proportion to the street flow ratios…
    g_ns = int(round(green_total * y_ns / flow_ratio))
    g_ew = int(round(green_total - g_ns))
    # …then lift any phase below the minimum green, recomputing the other side
    # so the cycle stays exactly what was asked for.
    if g_ns < min_green:
        g_ns = min_green
        g_ew = int(round(green_total - g_ns))
    if g_ew < min_green:
        g_ew = min_green
        g_ns = int(round(green_total - g_ew))

    return TimingPlan(
        cycle_s=g_ns + g_ew + lost_int,
        cycle_source=cycle_source,
        yellow_s=cfg.YELLOW_S,
        all_red_s=cfg.ALL_RED_S,
        phases=[
            TimingPhase(street="NS", green_s=g_ns),
            TimingPhase(street="EW", green_s=g_ew),
        ],
        min_green_s=min_green,
        max_cycle_s=int(cfg.MAX_CYCLE_S),
    )
