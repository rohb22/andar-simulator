"""The local SUMO-GUI play helper (no GUI is launched in these tests)."""

from app.api.play import _timing_plan


def test_timing_plan_rebuilds_the_stored_api_plan() -> None:
    plan = _timing_plan(
        {
            "cycle_s": 45,
            "cycle_source": "webster",
            "yellow_s": 3,
            "all_red_s": 1,
            "phases": [
                {
                    "name": "northbound",
                    "green_s": 13,
                    "left_turns": "permitted",
                    "movements": [["201", "-202"]],
                }
            ],
            "min_green_s": 7,
            "max_cycle_s": 240,
        }
    )

    assert plan.cycle_s == 45
    assert plan.yellow_s == 3
    assert plan.all_red_s == 1
    assert plan.phases[0].name == "northbound"
    assert plan.phases[0].green_s == 13
    assert plan.phases[0].movements == [["201", "-202"]]
    assert plan.min_green_s == 7
    assert plan.max_cycle_s == 240
