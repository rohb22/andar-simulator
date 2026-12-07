"""GEH validation at the data's own granularity (Task 2.12, AGENTS.md §10).

GEH compares a simulated count with an observed one:

    GEH = sqrt(2 * (sim - obs)**2 / (sim + obs))

with the convention ``GEH(0, 0) = 0`` (agreement on "no traffic") and the usual
threshold ``GEH < 5`` for one interval to count as a match.

The rule this module exists for: **validation is never finer than the data**.
Running GEH per turn against the ASSUMED turn split (Task 2.3) would only
validate the assumption itself — the simulated flows were built by splitting the
observed totals with that very split, so a good per-turn GEH would say nothing
about the network. Granularity therefore follows the upload format:

* ``full``               -> ``turn``:         ``(approach, turn)`` pairs;
* ``simple_approach``    -> ``approach``:     one pair per approach;
* ``simple_intersection``-> ``intersection``: one pair of intersection totals.

Observed counts describe the time the upload actually covers; simulated counts
are already the evaluation-window counts (warm-up excluded). Observed values are
therefore rescaled to the eval window BEFORE comparing:

    obs_eval = obs * eval_s / covered_seconds

Status (docs/assumptions.md C11): at least 85% of the compared values with
GEH < 5 -> ``"matches"``; comparisons exist but fall below that ->
``"does_not_match"``; nothing to compare -> ``"no_data"``. A count present on
one side only stays in the comparison and contributes 0 on the other side: a
missing movement is a real mismatch, not a pair to drop.

The result shape matches ``GehReport`` in ``docs/api.md`` (the API contract), so
``turn`` is ``""`` at the approach and intersection levels.
"""

import math

# An interval matches when its GEH is below this (AGENTS.md §10: "GEH < 5 for
# most intervals is the usual target").
GEH_MATCH_LIMIT = 5.0
# ... and "most" is made concrete as a share of compared values (Task 2.12,
# docs/assumptions.md C11). These are the validation rule, not tuning knobs, so
# they live here rather than in config.py (same convention as webster.py).
MATCH_MIN_PCT = 85.0

# The three comparison granularities `geh_report` understands.
LEVELS = ("turn", "approach", "intersection")

# Upload format (Task 2.1) -> the finest level that format can honestly support.
_FORMAT_TO_LEVEL = {
    "full": "turn",
    "simple_approach": "approach",
    "simple_intersection": "intersection",
}


def geh(sim: float, obs: float) -> float:
    """Return the GEH statistic for one simulated/observed count pair.

    ``sqrt(2 * (sim - obs)**2 / (sim + obs))``; 0.0 when both counts are 0.
    Negative counts are impossible and raise `ValueError` instead of producing
    a meaningless square root (the numerator squares the difference, so a
    negative input would otherwise slip through unnoticed).
    """
    sim = float(sim)
    obs = float(obs)
    if sim < 0.0 or obs < 0.0:
        raise ValueError(
            f"GEH needs non-negative counts, got sim={sim!r}, obs={obs!r}"
        )
    total = sim + obs
    if total == 0.0:
        return 0.0
    return math.sqrt(2.0 * (sim - obs) ** 2 / total)


def geh_level(demand_format: str) -> str:
    """Map an upload format to the granularity its GEH may be computed at.

    ``full`` -> ``turn``; ``simple_approach`` -> ``approach``;
    ``simple_intersection`` -> ``intersection``. An unknown format raises
    `ValueError` rather than guessing a level: the format names are owned by
    ``app.demand.csv_parse`` (Task 2.1).
    """
    try:
        return _FORMAT_TO_LEVEL[demand_format]
    except KeyError:
        raise ValueError(
            f"unknown demand format {demand_format!r}; expected one of "
            + ", ".join(sorted(_FORMAT_TO_LEVEL))
        ) from None


def geh_report(
    obs_counts: dict,
    sim_pairs: dict,
    level: str,
    eval_s: int,
    covered_seconds: int,
) -> dict:
    """Compare observed counts with simulated `(approach, turn)` counts.

    `obs_counts` is the uploaded data at ITS OWN granularity:

    * ``(approach, turn)``-keyed for full-format data (the only shape allowed at
      ``level="turn"``);
    * bare-approach-keyed (``{"N": 300}``) OR ``(approach, turn)``-keyed for
      ``level="approach"`` — either way the values are summed per approach;
    * any keys for ``level="intersection"`` — the uploaded totals are summed.

    `sim_pairs` is the simulated completed-trip count keyed ``(approach, turn)``
    (``app.sim.metrics.parse_vehroute``); coarser levels sum it.

    Observed values are rescaled from the upload's covered time to the eval
    window first (``obs * eval_s / covered_seconds``); the simulated counts
    already describe exactly the eval window.

    WHY the level is chosen by the caller and never refined here: per-turn GEH
    against the assumed turn split would only validate the assumption itself.
    The simulation was fed those assumed splits, so turn-level agreement cannot
    say anything about the network, the demand model, or the plan. Granularity
    follows the data; a finer number would be fabricated precision.

    Returns ``{"status", "level", "pct_under_5", "pairs"}`` where each pair is
    ``{"approach", "turn", "observed", "simulated", "geh"}`` — `turn` is ``""``
    at the approach and intersection levels, as ``GehReport`` in docs/api.md
    specifies. Both-zero pairs are compared like any other (GEH 0), but a
    side with no keys at all and no opposite side to compare yields
    ``"no_data"``: an empty comparison must never look like a pass.
    """
    if level not in LEVELS:
        raise ValueError(
            f"unknown GEH level {level!r}; expected one of " + ", ".join(LEVELS)
        )
    eval_s = float(eval_s)
    covered_seconds = float(covered_seconds)
    if eval_s <= 0.0:
        raise ValueError(f"eval_s must be positive, got {eval_s!r}")
    if covered_seconds <= 0.0:
        raise ValueError(
            f"covered_seconds must be positive, got {covered_seconds!r}"
        )

    scale = eval_s / covered_seconds
    obs_eval = {}
    for key, value in obs_counts.items():
        value = float(value)
        if value < 0.0:
            raise ValueError(
                f"observed count for {key!r} is negative ({value!r})"
            )
        obs_eval[key] = value * scale
    sim = {key: float(value) for key, value in sim_pairs.items()}

    if level == "turn":
        obs_by_key = _turn_keys(obs_eval, "observed")
        sim_by_key = _turn_keys(sim, "simulated")
        pairs = [
            _pair(key[0], key[1], obs_by_key.get(key, 0.0), sim_by_key.get(key, 0.0))
            for key in _sorted_keys(obs_by_key, sim_by_key)
        ]
    elif level == "approach":
        obs_by_key = _sum_by(obs_eval, _approach_of)
        sim_by_key = _sum_by(sim, _approach_of)
        pairs = [
            _pair(key, "", obs_by_key.get(key, 0.0), sim_by_key.get(key, 0.0))
            for key in _sorted_keys(obs_by_key, sim_by_key)
        ]
    else:
        # One comparison of totals; an empty comparison is no data at all.
        pairs = []
        if obs_eval or sim:
            pairs = [
                _pair(
                    "",
                    "",
                    math.fsum(obs_eval.values()),
                    math.fsum(sim.values()),
                )
            ]

    if not pairs:
        status = "no_data"
        pct_under_5 = 0.0
    else:
        under = sum(1 for pair in pairs if pair["geh"] < GEH_MATCH_LIMIT)
        pct_under_5 = round(100.0 * under / len(pairs), 1)
        status = "matches" if pct_under_5 >= MATCH_MIN_PCT else "does_not_match"

    return {
        "status": status,
        "level": level,
        "pct_under_5": pct_under_5,
        "pairs": pairs,
    }


def _turn_keys(counts: dict, side: str) -> dict:
    """Normalize a count dict to ``(approach, turn)`` string keys.

    Turn-level validation needs a turn on both sides. A bare approach key on
    either side means the data is coarser than the requested level, which is a
    caller error: quietly inventing a turn (or dropping the value) would hide
    exactly the assumption this module refuses to validate.
    """
    keys = {}
    for key, value in counts.items():
        if not isinstance(key, tuple) or len(key) != 2:
            raise ValueError(
                f"turn-level GEH needs (approach, turn) keys on the {side} "
                f"side; got {key!r} — per-turn validation is only possible "
                "with full-format counts (never finer than the data)"
            )
        keys[(str(key[0]), str(key[1]))] = value
    return keys


def _approach_of(key) -> str:
    """The approach part of a count key: tuple keys are ``(approach, turn)``."""
    return str(key[0]) if isinstance(key, tuple) else str(key)


def _sum_by(counts: dict, key_of) -> dict:
    """Sum values into coarser keys (used to aggregate turns up to approaches)."""
    totals = {}
    for key, value in counts.items():
        label = key_of(key)
        totals[label] = totals.get(label, 0.0) + value
    return totals


def _sorted_keys(*mappings) -> list:
    """Every key from the given mappings, sorted for a deterministic report."""
    keys = set()
    for mapping in mappings:
        keys.update(mapping)
    return sorted(keys, key=_sort_key)


def _sort_key(key) -> tuple:
    if isinstance(key, tuple):
        return (str(key[0]), str(key[1]))
    return (str(key), "")


def _pair(approach: str, turn: str, observed: float, simulated: float) -> dict:
    """One comparison entry; GEH is computed from the reported values."""
    observed = _clean(observed)
    simulated = _clean(simulated)
    return {
        "approach": approach,
        "turn": turn,
        "observed": observed,
        "simulated": simulated,
        "geh": geh(simulated, observed),
    }


def _clean(value: float):
    """Report whole counts as ints; keep fractional (rescaled) counts at 2 dp."""
    if abs(value - round(value)) < 1e-9:
        return int(round(value))
    return round(value, 2)
