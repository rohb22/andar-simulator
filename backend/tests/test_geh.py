"""Tests for GEH validation at the data's own granularity (Task 2.12).

GEH is pure arithmetic, so every expected number is worked out in a comment:

    GEH = sqrt(2 * (sim - obs)**2 / (sim + obs))

The status rule is the one in docs/assumptions.md C11: at least 85% of the
compared values with GEH < 5 -> "matches". A count present on one side only
stays in the comparison as 0 on the other side (a real mismatch, not a dropped
pair).

A note on the Task 2.12 illustration "5 pairs, 4 under 5 -> matches": 4/5 is
80%, below the 85% rule stated in the same task, in docs/assumptions.md C11 and
restated by the GEH step that implements it. The 85% rule wins here — labelling
80% as "matches" would present results AGENTS.md §10 calls untrustworthy. The
test below pins that reading explicitly.
"""

import math

import pytest

from app.optimize.geh import geh, geh_level, geh_report

# Unit windows: one hour of evaluated simulation with one hour of counts, so no
# rescaling happens unless a test deliberately asks for it.
FULL_WINDOW = 3600


def _by_key(report: dict) -> dict:
    """Index the report's pairs by ``(approach, turn)`` for readable asserts."""
    return {
        (pair["approach"], pair["turn"]): pair for pair in report["pairs"]
    }


def test_geh_is_zero_for_identical_counts() -> None:
    assert geh(100, 100) == 0.0
    assert geh(0, 0) == 0.0


def test_geh_matches_the_hand_computed_value() -> None:
    # sim 100, obs 80:
    #   (sim - obs)^2 = 20^2 = 400
    #   2 * 400 / (100 + 80) = 800 / 180 = 4.4444...
    #   sqrt(4.4444...) = 2.108185...
    assert abs(geh(100, 80) - 2.108) < 0.01
    assert math.isclose(geh(100, 80), math.sqrt(800.0 / 180.0), rel_tol=1e-12)


def test_geh_rejects_negative_counts() -> None:
    with pytest.raises(ValueError):
        geh(-1, 50)
    with pytest.raises(ValueError):
        geh(50, -1)


def test_geh_level_maps_each_upload_format() -> None:
    assert geh_level("full") == "turn"
    assert geh_level("simple_approach") == "approach"
    assert geh_level("simple_intersection") == "intersection"

    # An unknown format must fail loudly, not silently pick a granularity.
    with pytest.raises(ValueError) as error:
        geh_level("simple_everything")
    assert "full" in str(error.value)


def test_turn_level_report_flags_a_match_at_85_percent() -> None:
    # 7 pairs: six exact matches (GEH 0) and one mismatch.
    obs = {
        ("N", "L"): 40,
        ("N", "T"): 300,
        ("N", "R"): 60,
        ("S", "L"): 35,
        ("S", "T"): 280,
        ("S", "R"): 55,
        ("E", "T"): 200,
    }
    sim = {
        ("N", "L"): 40,
        ("N", "T"): 300,
        ("N", "R"): 60,
        ("S", "L"): 35,
        ("S", "T"): 280,
        ("S", "R"): 55,
        ("E", "T"): 300,
    }

    report = geh_report(
        obs, sim, "turn", eval_s=FULL_WINDOW, covered_seconds=FULL_WINDOW
    )

    # (E, T): GEH = sqrt(2 * 100^2 / 500) = sqrt(40) = 6.3245... >= 5.
    # 6 of 7 under 5 -> 600 / 7 = 85.714...% -> 85.7% >= 85% -> matches.
    assert len(report["pairs"]) == 7
    assert report["level"] == "turn"
    assert report["pct_under_5"] == 85.7
    assert report["status"] == "matches"
    assert round(_by_key(report)[("E", "T")]["geh"], 4) == 6.3246
    assert _by_key(report)[("E", "T")]["observed"] == 200
    assert _by_key(report)[("E", "T")]["simulated"] == 300


def test_turn_level_report_flags_a_mismatch_below_85_percent() -> None:
    # 5 pairs, 3 under 5 (Task 2.12's own "3 of 5" case).
    obs = {
        ("N", "L"): 100,
        ("N", "T"): 200,
        ("N", "R"): 150,
        ("S", "L"): 120,
        ("S", "T"): 300,
    }
    sim = {
        ("N", "L"): 100,
        ("N", "T"): 200,
        ("N", "R"): 150,
        ("S", "L"): 220,
        ("S", "T"): 600,
    }

    report = geh_report(
        obs, sim, "turn", eval_s=FULL_WINDOW, covered_seconds=FULL_WINDOW
    )

    # (S, L): GEH = sqrt(2 * 100^2 / 340) = sqrt(58.8235...) = 7.6696 >= 5
    # (S, T): GEH = sqrt(2 * 300^2 / 900) = sqrt(200) = 14.1421 >= 5
    # 3 of 5 under 5 -> 60.0% < 85% -> does_not_match.
    assert report["pct_under_5"] == 60.0
    assert report["status"] == "does_not_match"
    assert round(_by_key(report)[("S", "L")]["geh"], 4) == 7.6696
    assert round(_by_key(report)[("S", "T")]["geh"], 4) == 14.1421

    # The "4 of 5" reading: 80% is still below the 85% rule, so it is a
    # mismatch. See the module docstring for why the 85% rule wins.
    sim_one_bad = dict(sim)
    sim_one_bad[("S", "T")] = 300
    four_of_five = geh_report(
        obs, sim_one_bad, "turn", eval_s=FULL_WINDOW, covered_seconds=FULL_WINDOW
    )
    assert four_of_five["pct_under_5"] == 80.0
    assert four_of_five["status"] == "does_not_match"


def test_report_is_no_data_without_any_counts() -> None:
    report = geh_report(
        {}, {}, "turn", eval_s=FULL_WINDOW, covered_seconds=FULL_WINDOW
    )
    assert report["status"] == "no_data"
    assert report["pairs"] == []
    assert report["pct_under_5"] == 0.0
    assert report["level"] == "turn"


def test_report_rejects_bad_inputs() -> None:
    with pytest.raises(ValueError):
        geh_report({}, {}, "movement", eval_s=3600, covered_seconds=3600)
    with pytest.raises(ValueError):
        geh_report({}, {}, "approach", eval_s=0, covered_seconds=3600)
    with pytest.raises(ValueError):
        geh_report({}, {}, "approach", eval_s=3600, covered_seconds=0)
    with pytest.raises(ValueError):
        geh_report({"N": -5}, {}, "approach", eval_s=3600, covered_seconds=3600)
    # Turn level demands (approach, turn) observed keys: bare approach keys
    # would mean inventing a finer granularity than the data has.
    with pytest.raises(ValueError):
        geh_report(
            {"N": 300}, {}, "turn", eval_s=FULL_WINDOW,
            covered_seconds=FULL_WINDOW,
        )


def test_approach_level_rescales_observed_and_aggregates_sim_pairs() -> None:
    # The upload covers 3600 s (e.g. two 30-min bins) but only 1800 s are
    # evaluated, so observed totals are halved:
    #   N: 300 * 1800 / 3600 = 150
    #   S: 280 * 1800 / 3600 = 140
    obs = {"N": 300, "S": 280}
    sim_pairs = {
        ("N", "L"): 40,
        ("N", "T"): 70,
        ("N", "R"): 30,
        ("S", "L"): 25,
        ("S", "T"): 80,
        ("S", "R"): 20,
    }

    report = geh_report(obs, sim_pairs, "approach", eval_s=1800,
                        covered_seconds=3600)

    # Simulated per approach: N = 40 + 70 + 30 = 140; S = 25 + 80 + 20 = 125.
    # N: GEH = sqrt(2 * (140 - 150)^2 / 290) = sqrt(200 / 290) = 0.8305
    # S: GEH = sqrt(2 * (125 - 140)^2 / 265) = sqrt(450 / 265) = 1.3031
    # Both under 5 -> 100% -> matches.
    by_approach = {pair["approach"]: pair for pair in report["pairs"]}
    assert report["level"] == "approach"
    assert report["status"] == "matches"
    assert report["pct_under_5"] == 100.0
    assert len(report["pairs"]) == 2

    assert by_approach["N"]["turn"] == ""
    assert by_approach["N"]["observed"] == 150
    assert by_approach["N"]["simulated"] == 140
    assert round(by_approach["N"]["geh"], 4) == 0.8305

    assert by_approach["S"]["observed"] == 140
    assert by_approach["S"]["simulated"] == 125
    assert round(by_approach["S"]["geh"], 4) == 1.3031


def test_approach_level_sums_turn_keyed_observed_counts() -> None:
    # Full-format data is allowed at approach level too: turns are summed.
    obs = {("N", "L"): 100, ("N", "T"): 200, ("S", "T"): 140}
    sim_pairs = {("N", "T"): 290, ("S", "T"): 140}

    report = geh_report(
        obs, sim_pairs, "approach", eval_s=FULL_WINDOW,
        covered_seconds=FULL_WINDOW,
    )

    # N: obs = 100 + 200 = 300, sim = 290 ->
    #    GEH = sqrt(2 * 10^2 / 590) = sqrt(0.338983) = 0.5822
    # S: obs = sim = 140 -> GEH 0.0
    by_approach = {pair["approach"]: pair for pair in report["pairs"]}
    assert by_approach["N"]["observed"] == 300
    assert round(by_approach["N"]["geh"], 4) == 0.5822
    assert by_approach["S"]["observed"] == 140
    assert by_approach["S"]["geh"] == 0.0


def test_intersection_level_compares_totals_as_one_pair() -> None:
    # `simple_intersection` data: per-bin totals, no approach column.
    # Two 1-h bins cover 7200 s; the eval window is 3600 s, so the totals
    # halve: (300 + 320) * 3600 / 7200 = 310.
    obs = {"07:00-08:00": 300, "08:00-09:00": 320}
    sim_pairs = {
        ("N", "L"): 50,
        ("N", "T"): 150,
        ("N", "R"): 30,
        ("S", "L"): 20,
        ("S", "T"): 40,
        ("E", "T"): 10,
    }

    report = geh_report(
        obs, sim_pairs, "intersection", eval_s=3600, covered_seconds=7200
    )

    # Simulated total = 50 + 150 + 30 + 20 + 40 + 10 = 300.
    # GEH = sqrt(2 * (300 - 310)^2 / 610) = sqrt(200 / 610) = 0.5726.
    assert report["level"] == "intersection"
    assert report["status"] == "matches"
    assert report["pct_under_5"] == 100.0
    assert len(report["pairs"]) == 1

    pair = report["pairs"][0]
    assert pair["approach"] == ""
    assert pair["turn"] == ""
    assert pair["observed"] == 310
    assert pair["simulated"] == 300
    assert round(pair["geh"], 4) == 0.5726


def test_missing_observed_key_counts_as_zero_not_dropped() -> None:
    # (S, T) completed vehicles in the simulation but had no uploaded count.
    # Dropping it would hide the mismatch; counting obs = 0 exposes it.
    obs = {("N", "L"): 100}
    sim_pairs = {("N", "L"): 100, ("S", "T"): 80}

    report = geh_report(
        obs, sim_pairs, "turn", eval_s=FULL_WINDOW, covered_seconds=FULL_WINDOW
    )

    # 2 pairs compared; (N, L) GEH 0, (S, T):
    #   GEH = sqrt(2 * (80 - 0)^2 / 80) = sqrt(160) = 12.6491 >= 5
    # 1 of 2 under 5 -> 50% -> does_not_match.
    assert len(report["pairs"]) == 2
    assert report["pct_under_5"] == 50.0
    assert report["status"] == "does_not_match"
    pair = _by_key(report)[("S", "T")]
    assert pair["observed"] == 0
    assert pair["simulated"] == 80
    assert round(pair["geh"], 4) == 12.6491
