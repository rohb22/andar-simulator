"""Webster baselines: legacy two-phase, plus the K single-approach phases.

Two things live here:

* ``webster_two_phase`` — the original two-phase (North-South vs East-West)
  baseline of docs/tasks/phase-2.md Task 2.6. It is kept unchanged as the
  legacy plan shape and is still tested; the optimizer stopped using it in
  addendum Task P.4 (it now calls ``webster_phases``).
* ``webster_phases`` — the addendum (Task P.2) K-phase plan: **one
  single-approach phase per green**, each phase's demand taken from its own
  approach. ``phase_y_for_plan`` builds the per-phase flow ratios from
  PCU/h by edge and lane counts.

Both share the same Webster physics:

* the flow ratios ``y = q / (lanes * saturation_flow)`` per phase, summed into
  the intersection flow ratio ``Y``;
* lost time ``L`` = one clearance interval (yellow + all-red) per interchange,
  so ``L = 2 × (YELLOW_S + ALL_RED_S)`` for the two-phase plan and
  ``L = K × (YELLOW_S + ALL_RED_S)`` for a K-phase plan;
* the Webster optimum cycle ``C = (1.5 L + 5) / (1 - Y)``, clamped to
  ``[MIN_CYCLE_S, MAX_CYCLE_S]``; or an **operator-fixed** cycle, which is used
  as given and never recomputed (ANDAR operators often fix the cycle at the
  junction and only need the split), marked ``cycle_source="operator"``;
* the green split proportional to the per-phase flow ratios, with an operator
  **minimum hold** floor (default ``cfg.MIN_HOLD_S``; the configured
  ``MIN_GREEN_S`` can only raise it). ``min_hold_s`` is the clamp an operator
  sets when local practice needs longer holds; the other phases are recomputed
  so the cycle stays consistent with the requested ``C``.

The K-phase plan also has a **feasibility floor** on the cycle:
``min_cycle = K × (floor + YELLOW_S + ALL_RED_S)``. A single-approach
phase serves one approach, so each of the K phases needs its own hold
*and* its own clearance interval before the next approach can move; below that
cycle the phases cannot all get a usable green. The floor is applied to a free
Webster cycle (``C = max(C, min_cycle)``); an operator-set cycle is never
silently raised — a cycle shorter than the floor is refused, exactly as the
two-phase code refuses a cycle too short for two minimum greens
(``WebsterUnsatError``). A hold that cannot fit K phases inside ``MAX_CYCLE_S``
at all is a caller error (``ValueError``) with a plain instruction to lower the
hold or raise the cycle.

Model assumptions (the tasks that own each number record them in
``docs/assumptions.md``):

* One approach green at a time (addendum C1): safety by construction, at the
  cost of capacity — each phase gets ~cycle/K instead of ~cycle/2.
* Left turns are ``"permitted"`` in the phase record; single-approach phases
  have no opposing green to yield to (addendum C1). ``movements`` stays empty
  here: the Webster plan itself does not know the junction's connections; the
  optimizer (P.4) attaches the stored plan's movements.
* Saturation flow and PCU weights come from ``app.vehicle_params`` and are still
  GUESS values, so Webster output is an *estimate* until those are cited.
* ``lanes_by_approach`` / ``lanes_by_edge`` is the full approach width (left +
  through + right lanes) and every lane is assumed to discharge at the
  saturation flow — no lane-use penalties.

A saturated intersection (``Y`` at or above the limit below) raises
``WebsterUnsatError``: the caller (optimizer, Task 2.13) clamps the cycle to
``MAX_CYCLE_S`` and reports ``saturated: true``. This module never invents a
plan for demand it cannot serve.
"""

from dataclasses import dataclass, field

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
    """Demand cannot be served by the plan (see the module docstring)."""


@dataclass
class TimingPhase:
    """One green phase: ``name`` holds green for ``green_s`` seconds.

    Shape per ``docs/api.md`` `Phase` (addendum P.2): ``name`` (the approach
    label, or ``"Phase n"`` while unnamed), ``green_s``, ``left_turns`` and
    ``movements`` (``[[from_edge, to_edge], ...]``, all from one approach).
    ``webster_phases`` fills ``name`` from the phase plan; the optimizer (P.4)
    attaches the plan's ``movements``, because the TLS writer greens a phase by
    its movements.
    """

    name: str
    green_s: int
    # A single-approach green has no opposing green movement, so its turns
    # (including lefts) cannot conflict (docs/assumptions.md C1).
    left_turns: str = "permitted"
    movements: list[list[str]] = field(default_factory=list)


@dataclass
class TimingPlan:
    """A fixed-time plan; the `docs/api.md` ``TimingPlan`` schema.

    ``phases`` is ordered: two phases (NS, EW) from ``webster_two_phase`` or K
    single-approach phases from ``webster_phases``. ``cycle_source`` is
    ``"webster"`` when the cycle came from the formula and ``"operator"`` when
    a human fixed it and only the split was computed. Later tasks (candidates,
    TLS writer, plan text) import this class from here.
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
            TimingPhase(name="NS", green_s=g_ns),
            TimingPhase(name="EW", green_s=g_ew),
        ],
        min_green_s=min_green,
        max_cycle_s=int(cfg.MAX_CYCLE_S),
    )


# --- K single-approach phases (addendum Task P.2) ---------------------------

# Default phase names until the operator names them (Task P.5 editor).
DEFAULT_PHASE_NAME = "Phase {index}"


def phase_y_for_plan(
    pcu_by_edge: dict[str, float],
    lanes_by_edge: dict[str, int],
    phase_edges: list[str | None],
) -> list[float]:
    """Flow ratio ``y = q / (lanes * saturation_flow)`` for each phase's edge.

    ``phase_edges`` is one approach edge id per phase, in plan order (Task P.4
    builds it from the stored phase plan via the approach→edge map). A phase
    with no edge yet (``None``), or an edge absent from either mapping, gets
    ``0.0`` — no demand, so no invented green share. A missing/zero lane count
    is treated as one lane (``max(lanes, 1)``) rather than raising: a phase
    whose approach has no lane count still has to be split, and the plan's
    minimum-green floor keeps it usable. Pure: the inputs are not modified.
    """
    ratios: list[float] = []
    for edge in phase_edges:
        if edge is None:
            ratios.append(0.0)
            continue
        pcu = float(pcu_by_edge.get(edge) or 0.0)
        lanes = max(float(lanes_by_edge.get(edge) or 0), 1.0)
        ratios.append(pcu / lanes / SATURATION_FLOW_VPH_PER_LANE)
    return ratios


def _ratio_facts(phase_y: list[float], names: list[str]) -> str:
    """Per-approach flow ratios, busiest first, two decimals (error detail).

    A saturated message that names only the total Y leaves an operator guessing
    which arm is over capacity; listing each phase's own ratio answers that with
    the numbers the plan was built from.
    """
    pairs = sorted(zip(names, phase_y), key=lambda pair: -float(pair[1]))
    return ", ".join(f"{name} {float(ratio):.2f}" for name, ratio in pairs)


def _split_greens(
    phase_y: list[float], green_total: int, min_green: int
) -> list[int]:
    """Split ``green_total`` over the phases by their flow ratios.

    Rounds each share (``round(G * y_i / Y)``), gives the rounding residual to
    the busiest phase (first one on a tie) so the seconds add back up exactly,
    then lifts any phase below ``min_green`` and takes the lift back from the
    phases above the floor, busiest first. The total is preserved, so
    ``sum(greens) == green_total`` always.
    """
    flow_ratio = sum(phase_y)
    greens = [int(round(green_total * y / flow_ratio)) for y in phase_y]

    residual = green_total - sum(greens)
    if residual:
        busiest = max(range(len(phase_y)), key=lambda index: (phase_y[index], -index))
        greens[busiest] += residual

    below = [index for index, green in enumerate(greens) if green < min_green]
    if below:
        lift = sum(min_green - greens[index] for index in below)
        for index in below:
            greens[index] = min_green
        # The floor bump is paid for by the phases that have green to spare,
        # busiest first. `lift` can always be paid: the cycle floor guarantees
        # sum(greens) - K * min_green >= 0 (see webster_phases).
        for index in sorted(range(len(greens)), key=lambda i: (-greens[i], i)):
            if lift <= 0:
                break
            if index in below:
                continue
            spare = greens[index] - min_green
            take = min(lift, spare)
            greens[index] -= take
            lift -= take

    return greens


def webster_phases(
    phase_y: list[float],
    cfg,
    fixed_cycle_s: int | None = None,
    names: list[str] | None = None,
    min_hold_s: int | None = None,
) -> TimingPlan:
    """Compute the K-phase cycle and green split (addendum Task P.2).

    ``phase_y`` holds one flow ratio per phase, in plan order (see
    ``phase_y_for_plan``). ``cfg`` is the ``app.config`` module (or a stand-in
    exposing ``YELLOW_S``, ``ALL_RED_S``, ``MIN_GREEN_S``, ``MIN_CYCLE_S`` and
    ``MAX_CYCLE_S``), so tests can exercise constraint edges. ``min_hold_s`` is
    the operator's clamp (default ``cfg.MIN_HOLD_S``, or ``MIN_GREEN_S`` when a
    stand-in config has no hold): every phase is held at least this long, so it
    replaces ``MIN_GREEN_S`` as the floor of the green assembly.

    With ``K = len(phase_y)``:

    * ``L = K × (YELLOW_S + ALL_RED_S)`` — a K-phase plan interchanges K times
      per cycle, once per approach;
    * ``Y = Σ phase_y``; a free cycle raises ``WebsterUnsatError`` when
      ``Y >= 0.97`` (no useful delay minimum) and an operator cycle when
      ``Y >= 1.0`` (demand exceeds capacity), as in the two-phase baseline;
    * free cycle ``C = (1.5 L + 5) / (1 - Y)`` clamped to
      ``[MIN_CYCLE_S, MAX_CYCLE_S]``; an operator cycle is used exactly and an
      out-of-range one is a caller error (``ValueError``, never clamped);
    * ``C = max(C, K × (floor + YELLOW_S + ALL_RED_S))`` — each single-approach
      phase needs its floor (``max(MIN_GREEN_S, min_hold_s)``) plus its own
      clearance, so a shorter cycle cannot serve K phases. An operator cycle
      below that floor is refused (``WebsterUnsatError``), never silently
      raised;
    * ``g_i = round(G × phase_y_i / Y)`` with ``G = C - L``, floored at the
      floor (the phases above the floor pay for the lift, so the cycle stays
      exactly ``C``).

    A floor that cannot fit the longest allowed cycle raises ``ValueError`` with
    a plain message ("minimum hold X s does not fit K phases within a Y s
    cycle"): the operator must lower the hold or raise the cycle.

    ``names`` must match ``phase_y`` in length; it defaults to
    ``"Phase 1"…"Phase K"`` until the operator names the phases. The phases are
    returned with ``left_turns="permitted"`` and empty ``movements``; the
    optimizer (P.4) attaches the movements from the phase plan the split was
    built from.
    """
    y_values = [float(y) for y in phase_y]
    phase_count = len(y_values)
    if phase_count < 1:
        raise ValueError(
            "a phase plan needs at least one phase (got an empty phase list)"
        )
    if any(y < 0 for y in y_values):
        raise ValueError(f"phase flow ratios cannot be negative: {y_values!r}")
    if names is None:
        names = [
            DEFAULT_PHASE_NAME.format(index=index + 1)
            for index in range(phase_count)
        ]
    elif len(names) != phase_count:
        raise ValueError(
            f"{len(names)} phase names for {phase_count} phases — every phase "
            "needs exactly one name"
        )

    flow_ratio = sum(y_values)

    if fixed_cycle_s is None:
        if flow_ratio >= FREE_CYCLE_MAX_Y:
            raise WebsterUnsatError(
                f"total flow ratio Y = {flow_ratio:.2f} is at or above "
                f"{FREE_CYCLE_MAX_Y}: the intersection is saturated, so a "
                "free-cycle Webster plan cannot serve this demand — "
                f"per-approach flow ratios: {_ratio_facts(y_values, names)} "
                "(clamp the cycle to MAX_CYCLE_S and report it as saturated)"
            )
    elif flow_ratio >= FIXED_CYCLE_MAX_Y:
        raise WebsterUnsatError(
            f"total flow ratio Y = {flow_ratio:.2f} is at or above "
            f"{FIXED_CYCLE_MAX_Y}: demand exceeds capacity, so no green split "
            f"of a {fixed_cycle_s} s cycle can clear it — per-approach flow "
            f"ratios: {_ratio_facts(y_values, names)}"
        )

    # Lost time per cycle: one interchange (yellow + all-red) per phase.
    lost_s = phase_count * (cfg.YELLOW_S + cfg.ALL_RED_S)
    # Whole seconds, so the returned greens always add back up to the cycle.
    lost_int = int(round(lost_s))

    # The operator's hold is the floor of every green: a phase held 7 s is
    # mathematically fine but not executable by a person, so the configured
    # minimum green can only raise it, never lower it.
    configured_hold = getattr(cfg, "MIN_HOLD_S", cfg.MIN_GREEN_S)
    hold_s = int(configured_hold) if min_hold_s is None else int(min_hold_s)
    min_green = max(int(cfg.MIN_GREEN_S), hold_s)
    # Each single-approach phase needs its floor and clearance, so K phases
    # need at least this cycle (docs/assumptions.md C1).
    min_cycle_s = phase_count * min_green + lost_int
    if min_cycle_s > cfg.MAX_CYCLE_S:
        raise ValueError(
            f"minimum hold {min_green} s does not fit {phase_count} phases "
            f"within a {int(cfg.MAX_CYCLE_S)} s cycle — lower the hold or "
            "raise the cycle"
        )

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

    if cycle_s < min_cycle_s:
        if cycle_source == "operator":
            raise WebsterUnsatError(
                f"operator cycle {cycle_s} s is too short for {phase_count} "
                f"single-approach phases plus clearance (needs at least "
                f"{min_cycle_s} s: {phase_count} × ({min_green} s hold + "
                "yellow + all-red))"
            )
        # Free cycle: raise it to the K-phase feasibility floor. This is a
        # geometric floor (K holds + K clearances), not a demand claim.
        cycle_s = min_cycle_s

    green_total = cycle_s - lost_int
    if flow_ratio <= 0:
        raise ValueError(
            "total flow ratio Y is 0: no demand on any phase, nothing to split"
        )

    greens = _split_greens(y_values, green_total, min_green)

    return TimingPlan(
        cycle_s=sum(greens) + lost_int,
        cycle_source=cycle_source,
        yellow_s=cfg.YELLOW_S,
        all_red_s=cfg.ALL_RED_S,
        phases=[
            TimingPhase(name=names[index], green_s=greens[index])
            for index in range(phase_count)
        ],
        min_green_s=min_green,
        max_cycle_s=int(cfg.MAX_CYCLE_S),
    )
