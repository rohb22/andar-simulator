"""Human-executable plan text (docs/tasks/phase-2.md Task 2.14).

A result that only a developer can read is not a recommendation. This module
turns one `optimize_period` result (Task 2.13) into the plan text AGENTS.md §9
asks for: a short, printable sheet that a traffic enforcer or an operator can
follow at the junction.

Two framings, same numbers:

* ``enforcer_plan_text`` — for an **unsignalized** junction that the optimizer
  converted into a two-phase signal (``after.label == "enforcer"``). The reader
  is waving traffic through by hand, so the phases read "Hold North-South
  traffic N seconds".
* ``signalized_plan_text`` — for an existing signal (``after.label ==
  "candidate"``). The reader is programming a controller, so the phases read
  "Green to North-South N seconds (+3 s yellow, 1 s all-red)".

Both end with three footer lines, in this order, never omitted:

* ``Source:`` — the numbers come from microsimulation, not a field survey
  (AGENTS.md §9: "Always label results as simulated estimates");
* ``Validation:`` — the GEH verdict **with its level**, because a match at
  intersection level says far less than one at turn level (AGENTS.md §10);
* ``Objective:`` — the function and weights the plan was chosen by
  (AGENTS.md §9: "Store the chosen objective with every result").

Honesty carried into the text (AGENTS.md §7): when the demand was uploaded
without a turn/class/approach breakdown, the plan repeats every assumption that
filled the gap (``assumptions_text``), and marks an operator-set cycle as
``operator-set — split by demand`` so nobody credits the tool with choosing a
cycle the human fixed.

Everything here is pure formatting of an existing result dict: no SUMO, no I/O,
no numbers invented. The only values written are the ones the result carries.
"""

from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone

# The AGENTS.md §9 objective, verbatim. Stored with every plan (docs/api.md
# `PlanOutput.objective`) so a plan can never be read without its criterion.
OBJECTIVE_TEXT = "min w1*avg_delay + w2*avg_queue - w3*throughput"

# Street groups as a reader says them. Two phases only (Task 2.6).
_STREET_NAMES = {"NS": "North-South", "EW": "East-West"}

# Footer wording, shared so both framings cannot drift apart.
_SOURCE_LINE = (
    "Source: microsimulation (SUMO) — simulated estimate, not a field measurement."
)
_DEMAND_BASIS_LINE = (
    "Demand basis: observed totals + assumed splits "
    "(assumed values are editable in the demand page):"
)


# --------------------------------------------------------------------------
# Text
# --------------------------------------------------------------------------


def plan_header(name: str, window: str, period_label: str) -> str:
    """The two identifying lines every plan starts with (AGENTS.md §9)."""
    return f"Intersection: {name}\nPeriod: {window} ({period_label})"


def enforcer_plan_text(period_result: dict, name: str = "Intersection") -> str:
    """Plan text for a hand-controlled junction (the AGENTS.md §9 example).

    `name` is the project's intersection name; the default keeps the function
    usable on a bare result (e.g. in a test or a printout) without inventing a
    location.
    """
    plan = _plan_dict(period_result["plan"])
    greens = _greens(plan)
    lines = [
        plan_header(name, period_result["window"], period_result["period_label"]),
        f"  Phase 1: Hold {_street('NS')} traffic {greens['NS']} seconds "
        "(left turns allowed)",
        f"  Phase 2: Hold {_street('EW')} traffic {greens['EW']} seconds",
        "  " + _cycle_line(plan),
        _expected_line(period_result),
    ]
    return "\n".join(_with_assumptions_and_footer(period_result, lines))


def signalized_plan_text(period_result: dict, name: str = "Intersection") -> str:
    """Plan text for an existing signal: the same greens as controller timing.

    The clearance times are attached to each green instead of appearing only in
    the cycle line, because an operator programming a controller places yellow
    and all-red after the green they terminate.
    """
    plan = _plan_dict(period_result["plan"])
    greens = _greens(plan)
    yellow = _seconds(plan["yellow_s"])
    all_red = _seconds(plan["all_red_s"])
    lines = [
        plan_header(name, period_result["window"], period_result["period_label"]),
        f"  Phase 1: Green to {_street('NS')} {greens['NS']}s "
        f"(+{yellow}s yellow, {all_red}s all-red)",
        f"  Phase 2: Green to {_street('EW')} {greens['EW']}s "
        f"(+{yellow}s yellow, {all_red}s all-red)",
        "  " + _cycle_line(plan),
        _expected_line(period_result),
    ]
    return "\n".join(_with_assumptions_and_footer(period_result, lines))


def assumptions_text(assumptions: list) -> str:
    """The assumption block, or ``""`` when the demand needed none.

    Empty for full-format data: there is nothing inferred to disclose, and an
    empty "Demand basis" heading would falsely suggest assumed values. The lines
    are generated from the list (kind + detail), so a new assumption kind shows
    up without touching this module.
    """
    if not assumptions:
        return ""
    lines = [_DEMAND_BASIS_LINE]
    for assumption in assumptions:
        data = _assumption_dict(assumption)
        lines.append(f"- {data['kind']}: {data['detail']}")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# API payload (docs/api.md `PlanOutput`)
# --------------------------------------------------------------------------


def plans_payload(optimize_results: list, project_name: str) -> dict:
    """`GET /projects/{id}/plans`-shaped payload: one `PlanOutput` per period.

    Only ``status == "complete"`` periods become plans: ``no_data`` and
    ``saturated`` results have no plan to execute, and inventing text for them
    would be exactly the silent fallback AGENTS.md §14 forbids. The skipped
    periods stay visible to the caller in its own result list.

    The plan ``kind`` follows the scenario the winner was simulated as
    (``after.label``): ``"enforcer"`` for a converted unsignalized junction,
    ``"signalized"`` otherwise.
    """
    generated_at = _now()
    plans = []
    for result in optimize_results:
        if result.get("status") != "complete":
            continue
        kind = "enforcer" if result["after"]["label"] == "enforcer" else "signalized"
        text = (
            enforcer_plan_text(result, name=project_name)
            if kind == "enforcer"
            else signalized_plan_text(result, name=project_name)
        )
        before = _metrics_mean(result, "before")
        after = _metrics_mean(result, "after")
        plans.append(
            {
                "period_id": result["period_id"],
                "period_label": result["period_label"],
                "window": result["window"],
                "kind": kind,
                "plan": _plan_dict(result["plan"]),
                "text": text,
                "before": before,
                "after": after,
                # After minus before: lower delay/queue and higher throughput
                # are improvements, so the sign says it without extra wording.
                "improvement": {
                    "delay_delta_s": _delta(after, before, "avg_delay_s"),
                    "queue_delta_veh": _delta(after, before, "avg_queue_veh"),
                    "throughput_delta_vph": _delta(
                        after, before, "throughput_vph"
                    ),
                },
                "validation": result["validation"],
                "demand_basis": result["demand_basis"],
                "assumptions": [
                    _assumption_dict(assumption)
                    for assumption in result.get("assumptions") or []
                ],
                "objective": OBJECTIVE_TEXT,
                "weights": dict(result["weights"]),
                "generated_at": generated_at,
            }
        )
    return {"generated_at": generated_at, "project": project_name, "plans": plans}


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _with_assumptions_and_footer(period_result: dict, lines: list[str]) -> list[str]:
    """Append the optional assumption block and the mandatory footer lines.

    One blank line separates the plan body from the disclosure block, so a
    printed sheet visibly stops being instructions and starts being caveats.
    """
    block = assumptions_text(period_result.get("assumptions") or [])
    if block:
        lines += ["", *block.splitlines()]
    lines += ["", *_footer_lines(period_result)]
    return lines


def _footer_lines(period_result: dict) -> list[str]:
    """The three closing lines: source, GEH verdict with level, objective."""
    validation = period_result["validation"]
    weights = period_result["weights"]
    return [
        _SOURCE_LINE,
        f"Validation: {validation['status']} at {validation['level']} level "
        f"({float(validation['pct_under_5']):.0f}% of values GEH<5)",
        f"Objective: {OBJECTIVE_TEXT}, weights {_weight(weights, 'w1')}, "
        f"{_weight(weights, 'w2')}, {_weight(weights, 'w3')}",
    ]


def _expected_line(period_result: dict) -> str:
    """The before → after delay line, rounded to whole seconds for reading."""
    before = _metric_mean(period_result, "before", "avg_delay_s")
    after = _metric_mean(period_result, "after", "avg_delay_s")
    return f"Expected: avg delay {before:.0f}s -> {after:.0f}s (simulated)"


def _cycle_line(plan: dict) -> str:
    """Cycle length plus clearance, marked ``operator-set`` when a human fixed it.

    The distinction matters at the junction: an operator who set 180 s must not
    read a tool-chosen cycle back out of the plan (AGENTS.md §9; Task 2.6).
    """
    clearance = _seconds(plan["yellow_s"] + plan["all_red_s"])
    if plan["cycle_source"] == "operator":
        return (
            f"Cycle: {plan['cycle_s']} seconds (operator-set — split by demand) "
            f"+ {clearance} seconds clearance per change"
        )
    return (
        f"Cycle: {plan['cycle_s']} seconds + {clearance} seconds "
        "clearance per change"
    )


def _metric_mean(period_result: dict, section: str, metric: str) -> float:
    """One mean metric from the ``before``/``after`` section of a result.

    Missing keys raise instead of printing a zero: a plan must never claim a
    delay the result did not measure.
    """
    try:
        return float(period_result[section]["metrics_mean"][metric])
    except KeyError as error:
        raise KeyError(
            f"result has no {section}.metrics_mean[{metric!r}] — the plan text "
            "only reports metrics a simulation actually produced"
        ) from error


def _metrics_mean(period_result: dict, section: str) -> dict:
    """The section's ``metrics_mean`` dict (the docs/api.md `Metrics` payload)."""
    try:
        return dict(period_result[section]["metrics_mean"])
    except KeyError as error:
        raise KeyError(
            f"result has no {section}.metrics_mean — cannot report "
            f"{section} metrics for a plan"
        ) from error


def _delta(after: dict, before: dict, metric: str) -> float:
    """``after - before`` for one metric; both sides must have been measured."""
    for side, values in (("after", after), ("before", before)):
        if metric not in values:
            raise KeyError(
                f"{side} metrics have no {metric!r} — cannot report a delta"
            )
    return float(after[metric]) - float(before[metric])


def _plan_dict(plan) -> dict:
    """A `TimingPlan` as a plain dict (``docs/api.md`` `PlanOutput.plan`).

    Results kept in memory hold the Task 2.6 dataclass; a result that already
    passed through ``optimizer.result_for_json`` holds a dict. Both are accepted
    so the plan text never depends on which stage produced the result.
    """
    if is_dataclass(plan) and not isinstance(plan, type):
        return asdict(plan)
    return dict(plan)


def _greens(plan: dict) -> dict[str, int]:
    """Green seconds per street; a plan without both phases is a caller bug.

    Accepts both phase shapes: the current one names the phase (``name``) and
    the pre-P.2 shape called it ``street``, so results stored before the
    single-approach phases still render their plan text.
    """
    greens: dict[str, int] = {}
    for phase in plan["phases"]:
        phase = _phase_dict(phase)
        name = phase.get("name")
        if name is None:
            name = phase["street"]
        greens[name] = int(phase["green_s"])
    missing = [street for street in _STREET_NAMES if street not in greens]
    if missing:
        raise KeyError(
            "plan is missing a green phase for "
            + ", ".join(missing)
            + f"; got phases {plan['phases']!r}"
        )
    return greens


def _phase_dict(phase) -> dict:
    """One `TimingPhase` (or an equivalent dict) as a plain dict."""
    if is_dataclass(phase) and not isinstance(phase, type):
        return asdict(phase)
    return dict(phase)


def _assumption_dict(assumption) -> dict:
    """One Task 2.3 `Assumption` (or an equivalent dict) as a plain dict."""
    if is_dataclass(assumption) and not isinstance(assumption, type):
        return asdict(assumption)
    return dict(assumption)


def _street(street: str) -> str:
    """``"NS"`` → ``"North-South"`` (the wording AGENTS.md §9 uses)."""
    return _STREET_NAMES[street]


def _seconds(value: float) -> str:
    """A duration without a pointless ``.0`` (4.0 → ``"4"``, 4.5 → ``"4.5"``)."""
    return f"{float(value):g}"


def _weight(weights: dict, name: str) -> str:
    """One objective weight for the footer (1.0 → ``"1"``, 0.05 → ``"0.05"``)."""
    if name not in weights:
        raise KeyError(
            f"result has no objective weight {name!r} — the plan cannot state "
            "the criterion it was chosen by"
        )
    return f"{float(weights[name]):g}"


def _now() -> str:
    """UTC timestamp for the payload (docs/api.md `generated_at: datetime`)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
