"""Bounded candidate grid around the Webster plan (docs/tasks/phase-2.md Task 2.7).

The optimizer must not search the whole (cycle, split) space: AGENTS §11 caps
compute, so this module emits a small, deterministic, ordered set of plans
around the Webster baseline. Task 2.10 scores each candidate by simulation and
picks the best one.

Search shape
------------

* **Cycle.** An operator-set cycle (``cycle_source == "operator"``) is never
  varied — a human fixed it, so only the split is searched. A free Webster
  cycle is swept over ``C_w - 20 .. C_w + 20`` in 10 s steps, clamped to
  ``[MIN_CYCLE_S, MAX_CYCLE_S]``.
* **Split.** The North-South share is scaled by ``s ∈ {0.8, 0.9, 1.0, 1.1,
  1.2}``; East-West takes the rest. The share is recovered from the Webster
  plan itself, so a candidate is "Webster's split, stretched or squeezed".

Why recovering the share from the plan is the same as scaling the Webster share
------------------------------------------------------------------------------
``generate_candidates`` receives only the plan, not the ``y``-ratios, so it
recovers the plan's own geometry:

    lost_s     = cycle_s - (g_NS + g_EW)      # 8 s with the default intervals
    green_base = g_NS + g_EW
    base_share = g_NS / green_base            # Webster's own NS share

For a candidate cycle ``C``: ``G = C - lost_s`` and
``g_NS = round(G * base_share * s)``, ``g_EW = G - g_NS``. Because
``base_share == y_NS / Y`` for the Webster plan, this is exactly
``round(G * s * y_NS / Y)`` — the Webster split scaled by ``s`` — without
needing the ratios. At ``C = C_w`` and ``s = 1`` it reproduces the base plan.

Both greens are held at or above ``MIN_GREEN_S`` (recomputing the other side so
the cycle stays exact). A candidate where both minimum greens cannot fit is
dropped rather than emitted invalid (AGENTS §9: enforce realistic constraints).
"""

from app.optimize.webster import TimingPhase, TimingPlan

# The two phase groups of a two-phase plan (same ids as webster.py).
NS_STREET = "NS"
EW_STREET = "EW"

# Cycle sweep around the Webster cycle, in seconds. Bounds fixed by Task 2.7,
# not tuning knobs, so they live here rather than in config.py.
CYCLE_OFFSETS_S = (-20, -10, 0, 10, 20)

# Split factors applied to the NS share, stored as integer percentages so the
# rounding is exact regardless of binary float representation (80 == s = 0.8).
SPLIT_PERCENTS = (80, 90, 100, 110, 120)


def _greens(plan: TimingPlan) -> dict[str, int]:
    """Green time per street of a plan, keyed by ``"NS"`` / ``"EW"``."""
    return {phase.street: phase.green_s for phase in plan.phases}


def _candidate_cycles(webster_plan: TimingPlan, cfg) -> list[int]:
    """Cycles to try: only the fixed cycle for an operator plan, else the sweep.

    ``unique(clamp(C_w ± 20 step 10, MIN_CYCLE_S..MAX_CYCLE_S))`` — clamping can
    collapse neighbours (a 51 s cycle yields 31 and 41, both clamped to 45), and
    duplicates are dropped. The list is sorted for deterministic tie-breaking.
    """
    if webster_plan.cycle_source == "operator":
        return [webster_plan.cycle_s]

    cycles: list[int] = []
    for offset in CYCLE_OFFSETS_S:
        cycle = int(
            min(
                max(webster_plan.cycle_s + offset, int(cfg.MIN_CYCLE_S)),
                int(cfg.MAX_CYCLE_S),
            )
        )
        if cycle not in cycles:
            cycles.append(cycle)
    return sorted(cycles)


def _split_greens(
    green_total: int, base_share: float, split_percent: int, min_green: int
) -> tuple[int, int] | None:
    """NS/EW greens for one candidate, or ``None`` if the minimums cannot fit.

    ``g_NS = round(G * base_share * s)``; ``g_EW`` takes the rest so
    ``g_NS + g_EW == G``. A phase below ``min_green`` is lifted and the other
    side recomputed; if the other side then falls below its own minimum the
    candidate is impossible and is dropped (never emitted invalid).
    """
    g_ns = int(round(green_total * base_share * split_percent / 100))
    g_ew = green_total - g_ns
    if g_ns < min_green:
        g_ns = min_green
        g_ew = green_total - g_ns
    if g_ew < min_green:
        g_ew = min_green
        g_ns = green_total - g_ew
    if g_ns < min_green or g_ew < min_green:
        return None
    return g_ns, g_ew


def _make_plan(
    template: TimingPlan, cycle_s: int, g_ns: int, g_ew: int, cfg
) -> TimingPlan:
    """Copy the template's intervals but replace the cycle and green split."""
    left_turns = {phase.street: phase.left_turns for phase in template.phases}
    return TimingPlan(
        cycle_s=cycle_s,
        cycle_source=template.cycle_source,
        yellow_s=template.yellow_s,
        all_red_s=template.all_red_s,
        phases=[
            TimingPhase(
                street=NS_STREET,
                green_s=g_ns,
                left_turns=left_turns.get(NS_STREET, "permitted"),
            ),
            TimingPhase(
                street=EW_STREET,
                green_s=g_ew,
                left_turns=left_turns.get(EW_STREET, "permitted"),
            ),
        ],
        min_green_s=int(cfg.MIN_GREEN_S),
        max_cycle_s=int(cfg.MAX_CYCLE_S),
    )


def generate_candidates(
    webster_plan: TimingPlan, cfg, max_n: int
) -> list[TimingPlan]:
    """Generate the bounded candidate grid around ``webster_plan``.

    Returns at most ``max_n`` plans, nearest first. The distance metric is
    ``|C - C_w| + |s - 1|`` (cycle offset in seconds plus split offset), so the
    base plan itself comes first and truncation keeps the closest neighbours.
    Identical ``(cycle, g_NS)`` pairs are kept once. The base plan is always
    included, whatever the cap (Task 2.7).

    ``cfg`` is the ``app.config`` module (or a stand-in exposing ``MIN_GREEN_S``,
    ``MIN_CYCLE_S`` and ``MAX_CYCLE_S``), so tests can exercise constraint edges
    without touching the real config.
    """
    if max_n < 1:
        raise ValueError(f"max_n must be at least 1, got {max_n!r}")

    min_green = int(cfg.MIN_GREEN_S)
    base_greens = _greens(webster_plan)
    g_ns_base = base_greens[NS_STREET]
    g_ew_base = base_greens[EW_STREET]

    # Recover the plan geometry: lost time and Webster's own NS share.
    green_base = g_ns_base + g_ew_base
    if green_base <= 0:
        raise ValueError(
            "the Webster plan has no green time to split "
            f"(g_NS={g_ns_base}, g_EW={g_ew_base})"
        )
    lost_s = webster_plan.cycle_s - green_base
    base_share = g_ns_base / green_base

    # (sort key, cycle, g_NS, plan). The base plan is key 0 and is inserted
    # first, so the stable sort keeps it first on any tie.
    entries: list[tuple[float, int, int, TimingPlan]] = [
        (0.0, webster_plan.cycle_s, g_ns_base, webster_plan)
    ]

    for cycle in _candidate_cycles(webster_plan, cfg):
        green_total = cycle - lost_s
        for split_percent in SPLIT_PERCENTS:
            greens = _split_greens(
                green_total, base_share, split_percent, min_green
            )
            if greens is None:
                continue
            g_ns, g_ew = greens
            key = abs(cycle - webster_plan.cycle_s) + abs(
                (split_percent - 100) / 100
            )
            entries.append(
                (key, cycle, g_ns, _make_plan(webster_plan, cycle, g_ns, g_ew, cfg))
            )

    entries.sort(key=lambda entry: (entry[0], entry[1], entry[2]))

    candidates: list[TimingPlan] = []
    seen: set[tuple[int, int]] = set()
    for _key, cycle, g_ns, plan in entries:
        identity = (cycle, g_ns)
        if identity in seen:
            continue
        seen.add(identity)
        candidates.append(plan)
        if len(candidates) >= max_n:
            break
    return candidates


def validate_plan(plan: TimingPlan, cfg) -> list[str]:
    """Return plain-language errors for a plan outside the allowed bounds.

    Checks what Task 2.7 mandates: every green at least ``MIN_GREEN_S`` and the
    cycle inside ``[MIN_CYCLE_S, MAX_CYCLE_S]``. An empty list means valid.
    """
    errors: list[str] = []

    if not (cfg.MIN_CYCLE_S <= plan.cycle_s <= cfg.MAX_CYCLE_S):
        errors.append(
            f"cycle {plan.cycle_s} s is outside the allowed "
            f"{cfg.MIN_CYCLE_S}-{cfg.MAX_CYCLE_S} s range"
        )

    for phase in plan.phases:
        if phase.green_s < cfg.MIN_GREEN_S:
            errors.append(
                f"{phase.street} green {phase.green_s} s is below the "
                f"{cfg.MIN_GREEN_S} s minimum"
            )

    return errors
