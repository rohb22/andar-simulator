"""The runtime-profile budgets (field vs thorough)."""

from app import config


def test_field_profile_is_the_smaller_enforcer_budget() -> None:
    field = config.profile_settings("field")

    assert field == {
        "seeds": [3, 7],
        "warmup_s": 60,
        "eval_s": 900,
        "max_candidates": 12,
        "max_workers": 2,
        "queue_output_period_s": 5,
    }


def test_thorough_profile_is_the_original_development_budget() -> None:
    thorough = config.profile_settings("thorough")

    assert thorough == {
        "seeds": [3, 7, 11],
        "warmup_s": 300,
        "eval_s": 1800,
        "max_candidates": 40,
        "max_workers": 4,
        "queue_output_period_s": 1,
    }


def test_unknown_profile_names_fall_back_to_field() -> None:
    assert config.profile_settings("typo") == config.profile_settings("field")
    assert config.profile_settings("") == config.profile_settings("field")


def test_pytest_runs_on_the_thorough_profile() -> None:
    # conftest.py pins ANDAR_PROFILE=thorough before app import.
    assert config.PROFILE == "thorough"
    assert config.SEEDS == [3, 7, 11]
    assert config.WARMUP_S == 300
    assert config.EVAL_S == 1800
    assert config.MAX_CANDIDATES == 40
    assert config.QUEUE_OUTPUT_PERIOD_S == 1
