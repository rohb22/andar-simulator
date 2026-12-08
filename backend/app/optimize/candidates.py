"""Bounded candidate grid around the Webster plan (Task 2.7, addendum P.4).

The optimizer must not search the whole (cycle, split) space: AGENTS §11 caps
compute, so this module emits a small, deterministic, ordered set of plans
around the Webster baseline. Task 2.10 scores each candidate by simulation and
picks the best one.

Search shape
------------

* **Cycle.** An operator-set cycle (``cycle_source == "operator"``) is never
  varied — a human fixed it, so only the split is searched. A free Webster
  cycle is swept over ``C_w - 20 .. C_w + 20`` in 10 s steps, clamped to
  ``[MIN_CYCLE_S, MAX_CYCLE_S]`` and never below the K-phase floor
  ``K × (hold + YELLOW_S + ALL_RED_S)``, where ``hold`` is the plan's own
  ``min_green_s`` (the operator's minimum hold): shorter than that, K
  single-approach phases cannot each get a hold plus clearance (addendum P.2).
* **Split.** The first phase's share of the plan's own green is scaled by
  ``s ∈ {0.8, 0.9, 1.0, 1.1, 1.2}``; the remaining phases take what is left,
  renormalized proportionally to their Webster shares. So a candidate is
  "Webster's split, with the first phase's share stretched or squeezed" and
  the other phases keep their proportions to each other. With ``K = 1`` there
  is no other phase to take the remainder, so the factor is a no-op and the
  plan is emitted once.

Why recovering the share from the plan is the same as scaling the Webster share
-------------------------------------------------------------------------------
``generate_candidates`` receives only the plan, not the ``y``-ratios, so it
recovers the plan's own geometry:

    lost_s     = cycle_s - Σ g_i                # K × (yellow + all-red)
    green_base = Σ g_i
    base_share_i = g_i / green_base             # Webster's own share, per phase

For a candidate cycle ``C``: ``G = C - lost_s``, ``w_0 = base_share_0 * s`` and
``w_i = base_share_i / Σ_{j>0} base_share_j × (1 - w_0)`` for the rest;
``g_i = round(G × w_i)``. Because ``base_share_i == y_i / Y`` for the Webster
plan, that is exactly ``round(G × s × y_0 / Y)`` for the first phase and the
Webster split of the remainder for the others — without needing the ratios. At
``C = C_w`` and ``s = 1`` it reproduces the base plan. For the legacy two-phase
plan this is the Task 2.7 rule unchanged (NS scaled, EW takes the rest).

Every green is held at or above the plan's hold (``max(MIN_GREEN_S,
min_hold_s)``) by the same proportional splitter Webster uses
(``webster._split_greens``), which pays for the floor from the phases above it
and keeps the cycle exact. A candidate whose cycle is below the K-phase floor is
never emitted (AGENTS §9: enforce realistic constraints).
"""

import math

from app.optimize.webster import TimingPhase, TimingPlan, _split_greens

# Cycle sweep around the Webster cycle, in seconds. Bounds fixed by Task 2.7,
# not tuning knobs, so they live here rather than in config.py.
CYCLE_OFFSETS_S = (-20, -10, 0, 10, 20)

# Split factors applied to the first phase's share, stored as integer
# percentages so the rounding is exact regardless of binary float
# representation (80 == s = 0.8).
SPLIT_PERCENTS = (80, 90, 100, 110, 120)


def _greens(plan: TimingPlan) -> list[int]:
    """Green seconds per phase, in plan order."""
    return [phase.green_s for phase in plan.phases]


def _phase_floor_s(plan: TimingPlan, cfg) -> int:
    """``K × (hold + yellow + all-red)``: the K-phase feasibility floor.

    Each single-approach phase needs its own hold and its own clearance before
    the next approach can move (addendum P.2), so a K-phase plan cannot run a
    shorter cycle. ``plan.min_green_s`` is the floor the plan was built with
    (the operator's hold, or ``MIN_GREEN_S`` for a legacy two-phase template).
    """
    clearance_s = plan.yellow_s + plan.all_red_s
    return int(
        math.ceil(len(plan.phases) * (_hold_floor(plan, cfg) + clearance_s))
    )


def _hold_floor(plan: TimingPlan, cfg) -> int:
    """The per-phase green floor a plan carries: its own hold, never below config."""
    return max(int(cfg.MIN_GREEN_S), int(plan.min_green_s))


def _candidate_cycles(webster_plan: TimingPlan, cfg) -> list[int]:
    """Cycles to try: only the fixed cycle for an operator plan, else the sweep.

    ``unique(clamp(C_w ± 20 step 10, max(MIN_CYCLE_S, K-phase floor)..MAX_CYCLE_S))``
    — clamping can collapse neighbours (a 51 s cycle yields 31 and 41, both
    clamped to 45), and duplicates are dropped. The list is sorted for
    deterministic tie-breaking.
    """
    if webster_plan.cycle_source == "operator":
        return [webster_plan.cycle_s]

    lower = max(int(cfg.MIN_CYCLE_S), _phase_floor_s(webster_plan, cfg))
    cycles: list[int] = []
    for offset in CYCLE_OFFSETS_S:
        cycle = int(
            min(max(webster_plan.cycle_s + offset, lower), int(cfg.MAX_CYCLE_S))
        )
        if cycle < lower:
            # The floor is above MAX_CYCLE_S: webster_phases refuses that plan,
            # so this is unreachable for a valid base, but never emit it anyway.
            continue
        if cycle not in cycles:
            cycles.append(cycle)
    return sorted(cycles)


def _weights(webster_plan: TimingPlan, split_percent: int) -> list[float] | None:
    """Per-phase weights (summing to 1) for one split factor, or ``None``.

    The first phase's Webster share is scaled by ``s``; the rest share the
    leftover in proportion to their Webster shares. ``K = 1`` is a no-op.
    """
    greens = _greens(webster_plan)
    green_base = sum(greens)
    if green_base <= 0:
        return None
    shares = [green / green_base for green in greens]

    if len(shares) == 1:
        return [1.0]

    first = shares[0] * split_percent / 100
    if first >= 1.0:
        # The first phase cannot take more than everything but the other
        # phases' minimum greens; the splitter floors them and takes the lift
        # from the first phase.
        return [1.0] + [0.0] * (len(shares) - 1)

    rest = sum(shares[1:])
    if rest <= 0:
        # K > 1 but every other phase has no green: a malformed template, so no
        # candidate is invented from it.
        return None
    return [first] + [share / rest * (1.0 - first) for share in shares[1:]]


def _make_plan(
    template: TimingPlan, cycle_s: int, greens: list[int], cfg
) -> TimingPlan:
    """Copy the template's phases, names and movements; replace cycle and greens."""
    return TimingPlan(
        cycle_s=cycle_s,
        cycle_source=template.cycle_source,
        yellow_s=template.yellow_s,
        all_red_s=template.all_red_s,
        phases=[
            TimingPhase(
                name=source.name,
                green_s=green,
                left_turns=source.left_turns,
                movements=[list(movement) for movement in source.movements],
            )
            for source, green in zip(template.phases, greens)
        ],
        min_green_s=max(int(cfg.MIN_GREEN_S), int(template.min_green_s)),
        max_cycle_s=int(cfg.MAX_CYCLE_S),
    )


def generate_candidates(
    webster_plan: TimingPlan, cfg, max_n: int
) -> list[TimingPlan]:
    """Generate the bounded candidate grid around ``webster_plan``.

    Returns at most ``max_n`` plans, nearest first. The distance metric is
    ``|C - C_w| + |s - 1|`` (cycle offset in seconds plus split offset), so the
    base plan itself comes first and truncation keeps the closest neighbours.
    Identical ``(cycle, greens)`` combinations are kept once. The base plan is
    always included, whatever the cap (Task 2.7).

    ``cfg`` is the ``app.config`` module (or a stand-in exposing ``MIN_GREEN_S``,
    ``MIN_CYCLE_S`` and ``MAX_CYCLE_S``), so tests can exercise constraint edges
    without touching the real config.
    """
    if max_n < 1:
        raise ValueError(f"max_n must be at least 1, got {max_n!r}")

    min_green = _hold_floor(webster_plan, cfg)
    base_greens = _greens(webster_plan)
    green_base = sum(base_greens)
    if green_base <= 0:
        raise ValueError(
            "the Webster plan has no green time to split "
            f"(greens={base_greens!r})"
        )
    # Recover the plan geometry: lost time per cycle and the greens to split.
    lost_int = webster_plan.cycle_s - green_base

    # (sort key, cycle, greens, plan). The base plan is key 0 and is inserted
    # first, so the stable sort keeps it first on any tie.
    entries: list[tuple[float, int, tuple[int, ...], TimingPlan]] = [
        (0.0, webster_plan.cycle_s, tuple(base_greens), webster_plan)
    ]

    for cycle in _candidate_cycles(webster_plan, cfg):
        green_total = cycle - lost_int
        for split_percent in SPLIT_PERCENTS:
            weights = _weights(webster_plan, split_percent)
            if weights is None:
                continue
            greens = _split_greens(weights, green_total, min_green)
            key = abs(cycle - webster_plan.cycle_s) + abs(
                (split_percent - 100) / 100
            )
            entries.append(
                (
                    key,
                    cycle,
                    tuple(greens),
                    _make_plan(webster_plan, cycle, greens, cfg),
                )
            )

    entries.sort(key=lambda entry: (entry[0], entry[1], entry[2]))

    candidates: list[TimingPlan] = []
    seen: set[tuple[int, tuple[int, ...]]] = set()
    for _key, cycle, greens, plan in entries:
        identity = (cycle, greens)
        if identity in seen:
            continue
        seen.add(identity)
        candidates.append(plan)
        if len(candidates) >= max_n:
            break
    return candidates


def validate_plan(plan: TimingPlan, cfg) -> list[str]:
    """Return plain-language errors for a plan outside the allowed bounds.

    Checks what Task 2.7 mandates and the addendum P.2 floor adds: every green
    at least the plan's hold (``max(MIN_GREEN_S, plan.min_green_s)``), the cycle
    inside ``[MIN_CYCLE_S, MAX_CYCLE_S]``, and the cycle long enough for K
    single-approach phases (``K × (hold + yellow + all-red)``). An empty list
    means valid.
    """
    errors: list[str] = []
    hold_s = _hold_floor(plan, cfg)

    if not (cfg.MIN_CYCLE_S <= plan.cycle_s <= cfg.MAX_CYCLE_S):
        errors.append(
            f"cycle {plan.cycle_s} s is outside the allowed "
            f"{cfg.MIN_CYCLE_S}-{cfg.MAX_CYCLE_S} s range"
        )

    phase_floor_s = len(plan.phases) * (
        hold_s + plan.yellow_s + plan.all_red_s
    )
    if plan.cycle_s < phase_floor_s:
        errors.append(
            f"cycle {plan.cycle_s} s is too short for {len(plan.phases)} "
            f"single-approach phases (each needs its hold plus "
            f"clearance: at least {phase_floor_s:g} s)"
        )

    for phase in plan.phases:
        if phase.green_s < hold_s:
            errors.append(
                f"{phase.name} green {phase.green_s} s is below the "
                f"{hold_s} s minimum hold"
            )

    return errors
