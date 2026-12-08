"""Human-executable plan text (docs/tasks/phase-2.md Task 2.14).

A result that only a developer can read is not a recommendation. This module
turns one `optimize_period` result (Task 2.13) into the plan text AGENTS.md §9
asks for: a short, printable sheet that a traffic enforcer or an operator can
follow at the junction.

Two framings, same numbers:

* ``enforcer_plan_text`` — for an **unsignalized** junction that the optimizer
  converted into a signal (``after.label == "enforcer"``). The reader is
  waving traffic through by hand, so every phase is one sentence:
  "Phase i: Hold <approach> N seconds (all turns allowed)".
* ``signalized_plan_text`` — for an existing signal (``after.label ==
  "candidate"``). The reader is programming a controller, so each phase reads
  "Phase i: Green to <approach> Ns (+3s yellow, 1s all-red)".

One line per phase, in the plan's own order (addendum P.3/P.4): a phase serves
exactly one approach, so "all turns allowed" is safe by construction and the
phase name comes from the stored/default phase plan ("Northbound",
"Arm 201", or the operator's own name).

Both carry the cycle line and — when the result says which bound shaped it —
a ``Why:`` sentence directly after it: "Short cycles keep delay low at this
traffic volume.", "Minimum hold 20 s applied — the cycle grew to fit it.",
"Fixed cycle 180 s applied." or the maximum-cycle wording. The sentence is
generated from the result's ``constraints.binding``, never invented here.

Directly after ``Expected:`` both texts name what the plan was compared with:
``Compared with: <description>`` from the result's own ``baseline`` (default
"unregulated junction (no signal or officer)", or the imported program / the
operator's entered plan). A result stored before explicit baselines existed has
no such line rather than an invented one.

Both end with three footer lines, in this order, never omitted:

* ``Source:`` — the numbers come from microsimulation, not a field survey
  (AGENTS.md §9: "Always label results as simulated estimates");
* ``Validation:`` — the GEH verdict **with its level**, because a match at
  intersection level says far less than one at turn level (AGENTS.md §10);
* ``Objective:`` — the function and weights the plan was chosen by
  (AGENTS.md §9: "Store the chosen objective with every result").

The very last line is the verdict: ``Recommendation: <text>`` (apply the
rotation, keep the current control, or the not-feasible explanation), so a
printed sheet carries the decision and not only the timings.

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

from app.optimize.verdict import verdict_for_scores

# The AGENTS.md §9 objective, verbatim. Stored with every plan (docs/api.md
# `PlanOutput.objective`) so a plan can never be read without its criterion.
OBJECTIVE_TEXT = "min w1*avg_delay + w2*avg_queue - w3*throughput"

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
    location. One line per phase, in the plan's order.
    """
    plan = _plan_dict(period_result["plan"])
    lines = [
        plan_header(name, period_result["window"], period_result["period_label"]),
        *[
            f"  Phase {index}: Hold {phase['name']} "
            f"{int(phase['green_s'])} seconds (all turns allowed)"
            for index, phase in enumerate(_phases(plan), start=1)
        ],
        "  " + _cycle_line(plan),
        *_why_lines(period_result),
        _expected_line(period_result),
        *_compared_lines(period_result),
    ]
    return "\n".join(_with_recommendation(period_result, lines))


def signalized_plan_text(period_result: dict, name: str = "Intersection") -> str:
    """Plan text for an existing signal: the same greens as controller timing.

    The clearance times are attached to each green instead of appearing only in
    the cycle line, because an operator programming a controller places yellow
    and all-red after the green they terminate. One line per phase, in order.
    """
    plan = _plan_dict(period_result["plan"])
    yellow = _seconds(plan["yellow_s"])
    all_red = _seconds(plan["all_red_s"])
    lines = [
        plan_header(name, period_result["window"], period_result["period_label"]),
        *[
            f"  Phase {index}: Green to {phase['name']} "
            f"{int(phase['green_s'])}s (+{yellow}s yellow, {all_red}s all-red)"
            for index, phase in enumerate(_phases(plan), start=1)
        ],
        "  " + _cycle_line(plan),
        *_why_lines(period_result),
        _expected_line(period_result),
        *_compared_lines(period_result),
    ]
    return "\n".join(_with_recommendation(period_result, lines))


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
        entry = {
            "period_id": result["period_id"],
            "period_label": result["period_label"],
            "window": result["window"],
            "kind": kind,
            "plan": _plan_dict(result["plan"]),
            "text": text,
            # The verdict first, structured for the UI banner; the same text is
            # the plan's final line (prints carry it too).
            "recommendation": recommendation_for(result),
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
        # Additive: what "current" meant for this comparison. Absent on results
        # stored before explicit baselines existed, so old payloads stay as they
        # were and the plan text has no Compared-with line.
        baseline = result.get("baseline")
        if baseline is not None:
            entry["baseline"] = dict(baseline)
        # Additive: which bound shaped the cycle. Absent on results stored
        # before operator clamps existed, so old payloads stay as they were.
        constraints = result.get("constraints")
        if constraints is not None:
            entry["constraints"] = {
                **constraints,
                "binding": list(constraints.get("binding") or []),
            }
        plans.append(entry)
    return {"generated_at": generated_at, "project": project_name, "plans": plans}


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _with_recommendation(period_result: dict, lines: list[str]) -> list[str]:
    """Append the disclosure block and close with the one-line verdict.

    The verdict is the final line so a printout — often just the bottom half of
    a page — still carries the decision, even when the rotation is not
    recommended. A result stored before verdicts existed gets the same sentence,
    computed from its own before/after scores.
    """
    block = assumptions_text(period_result.get("assumptions") or [])
    if block:
        lines += ["", *block.splitlines()]
    lines += ["", *_footer_lines(period_result)]
    lines.append(f"Recommendation: {recommendation_for(period_result)['text']}")
    return lines


def recommendation_for(period_result: dict) -> dict:
    """The result's verdict, or the same sentence from its measured scores."""
    return dict(
        period_result.get("recommendation")
        or verdict_for_scores(period_result["before"], period_result["after"])
    )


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


def compared_with(period_result: dict) -> str | None:
    """The explicit baseline sentence, or ``None`` when the result has none.

    "The current control performs better" is only actionable if the reader can
    see what "current" was simulated as, so the description the optimizer stored
    with the comparison is repeated verbatim. A result stored before explicit
    baselines existed carries no ``baseline``: it gets no line rather than an
    invented one.
    """
    baseline = period_result.get("baseline")
    if not isinstance(baseline, dict):
        return None
    description = baseline.get("description")
    if not isinstance(description, str) or description.strip() == "":
        return None
    return description


def _compared_lines(period_result: dict) -> list[str]:
    """The ``Compared with:`` line, placed after Expected and before the verdict."""
    description = compared_with(period_result)
    return [] if description is None else [f"Compared with: {description}"]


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


def _why_lines(period_result: dict) -> list[str]:
    """The ``Why:`` sentence, or nothing for a result with no constraints.

    The sentence names the bound that shaped the cycle. It is generated here,
    from the result's own ``constraints``, so the UI renders it verbatim and
    cannot reword a claim the optimizer did not make. A result stored before
    operator clamps existed carries no ``constraints``: it gets no sentence
    rather than an invented rationale.
    """
    constraints = period_result.get("constraints")
    if not constraints:
        return []

    binding = list(constraints.get("binding") or [])
    fixed = constraints.get("fixed_cycle_s")
    if "fixed_cycle" in binding and fixed is not None:
        return [f"  Why: Fixed cycle {int(fixed)} s applied."]
    if "min_hold" in binding:
        hold = int(constraints["min_hold_s"])
        return [
            f"  Why: Minimum hold {hold} s applied — the cycle grew to fit it."
        ]
    if "max_cycle" in binding:
        cycle = int(constraints["max_cycle_s"])
        return [
            f"  Why: Maximum cycle {cycle} s applied — the traffic needs the "
            "longest allowed cycle."
        ]
    return ["  Why: Short cycles keep delay low at this traffic volume."]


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


def _phases(plan: dict) -> list[dict]:
    """The plan's phases as plain dicts, in plan order.

    Each phase must carry ``name`` (the approach the phase serves) and
    ``green_s``; a plan without phases is a caller bug, never printed as an
    empty plan. Names come from the stored/default phase plan (P.2 replaced the
    two-phase ``NS``/``EW`` street ids, so only ``name`` is read).
    """
    phases = [_phase_dict(phase) for phase in plan["phases"]]
    if not phases:
        raise KeyError(f"plan has no phases to print; got {plan!r}")
    for phase in phases:
        for key in ("name", "green_s"):
            if key not in phase:
                raise KeyError(
                    f"phase {phase!r} has no {key!r} — a plan text needs one "
                    "named green per phase"
                )
    return phases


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
