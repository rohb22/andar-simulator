"""The one-line verdict carried by every optimized period.

A table of timings is not an answer at a busy junction: an operator has to know
whether to use the rotation, keep what is there, or hear that the junction
cannot be run one direction at a time at these volumes. This module owns those
three verdicts so the optimizer, the job payload and the plan text cannot drift
apart.

* ``apply_rotation`` — the rotation beats the current control.
* ``keep_current`` — it does not (the after score is not better than before);
  the rotation is still reported underneath with its numbers.
* ``not_feasible`` — Webster is infeasible even at the maximum cycle, so no
  rotation can serve the demand; the text names the capacity facts and the
  options a human has.

The texts are product copy, not a UI concern: the same string is returned in the
optimize result, listed for a skipped period, and printed as the final
``Recommendation:`` line of the plan. Nothing here recomputes a result; every
number is one the caller already measured.
"""

# The three verdict kinds, as carried in `recommendation.kind` (docs/api.md).
APPLY_ROTATION = "apply_rotation"
KEEP_CURRENT = "keep_current"
NOT_FEASIBLE = "not_feasible"

KEEP_CURRENT_TEXT = (
    "Not recommended here — the current control performs better at these "
    "volumes. Keep the current arrangement."
)


def _delay_seconds(evaluation: dict, key: str) -> float | None:
    """One mean delay from a before/after evaluation, or None when absent."""
    try:
        return float(evaluation["metrics_mean"][key])
    except (KeyError, TypeError):
        return None


def verdict_for_scores(before: dict, after: dict) -> dict:
    """``apply_rotation`` / ``keep_current`` from the two measured scores.

    A rotation is recommended only when its mean score is strictly lower than
    the current control's; equal scores keep the current arrangement, because a
    tie is not evidence for a change. The apply text pairs the verdict with the
    simulated delay change an operator actually cares about.
    """
    if float(after["score_mean"]) < float(before["score_mean"]):
        before_delay = _delay_seconds(before, "avg_delay_s")
        after_delay = _delay_seconds(after, "avg_delay_s")
        if before_delay is None or after_delay is None:
            # A result without delay means still has a measured score; say only
            # what is true rather than inventing a delay number.
            text = (
                "Use this rotation. It performs better than the current "
                "control at these volumes (simulated)."
            )
        else:
            text = (
                f"Use this rotation. Expected average delay: "
                f"{before_delay:.0f} -> {after_delay:.0f} seconds (simulated)."
            )
        return {"kind": APPLY_ROTATION, "text": text}
    return {"kind": KEEP_CURRENT, "text": KEEP_CURRENT_TEXT}


def verdict_not_feasible(names: list[str], ratios: list[float]) -> dict:
    """The refusal verdict for demand no single-approach plan can serve.

    ``names``/``ratios`` are the phase plan's approach names and their Webster
    flow ratios, in plan order. The text states the total Y and every arm's
    ratio (busiest first) because that is what tells an operator which arm to
    widen or divert before asking for a rotation.
    """
    pairs = sorted(
        zip(names, [float(ratio) for ratio in ratios]),
        key=lambda pair: -pair[1],
    )
    total = sum(ratio for _name, ratio in pairs)
    facts = ", ".join(f"{name} {ratio:.2f}" for name, ratio in pairs)
    if facts == "":
        facts = "no arm carries counted demand"
    busiest = pairs[0][0] if pairs else "the busiest arm"
    return {
        "kind": NOT_FEASIBLE,
        "text": (
            "This junction cannot be run one direction at a time at these "
            f"volumes: total Y = {total:.2f} ({facts}). Options: add a lane on "
            f"{busiest}, divert some traffic, or keep the current control."
        ),
    }


def recommendation_text(result: dict) -> str:
    """The verdict text for a result, computed when an older one lacks it.

    Results stored before verdicts existed carry no ``recommendation``; the
    before/after scores they do carry are enough to state the same verdict, so
    a plan text never loses its closing line.
    """
    recommendation = result.get("recommendation")
    if recommendation is not None:
        return str(recommendation["text"])
    return verdict_for_scores(result["before"], result["after"])["text"]
