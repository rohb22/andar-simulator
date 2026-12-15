"""Playback helpers (no GUI is launched in these tests)."""

from pathlib import Path

from app.api.play import (
    ANIMATION_RADIUS_M,
    _parse_fcd,
    _timing_plan,
    write_gui_settings,
)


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


def test_parse_fcd_keeps_only_frames_after_warmup_and_crops_to_crossing(
    tmp_path: Path, fixture_net: Path
) -> None:
    fcd = tmp_path / "fcd.xml"
    fcd.write_text(
        """<fcd-export>
  <timestep time="299.00"><vehicle id="old" x="1" y="1" angle="0" type="car"/></timestep>
  <timestep time="300.00"><vehicle id="a" x="1" y="2" angle="90" type="car"/></timestep>
  <timestep time="302.00"><vehicle id="b" x="3" y="4" angle="45" type="bus"/></timestep>
</fcd-export>""",
        encoding="utf-8",
    )
    plan = {
        "period_id": "am_peak",
        "period_label": "AM Peak",
        "window": "07:00-09:00",
    }

    payload = _parse_fcd(fcd, fixture_net, plan, 480, "1")

    assert [frame["t"] for frame in payload["frames"]] == [0.0, 2.0]
    assert payload["types"] == ["car", "bus"]
    assert payload["frames"][1]["vehicles"][0][3] == 1
    bounds = payload["bounds"]
    assert round(bounds["maxX"] - bounds["minX"], 1) == ANIMATION_RADIUS_M * 2
    assert round(bounds["maxY"] - bounds["minY"], 1) == ANIMATION_RADIUS_M * 2
    assert payload["edges"]


def test_gui_settings_opens_in_real_world_scheme(tmp_path: Path) -> None:
    path = write_gui_settings(tmp_path / "play")

    text = path.read_text(encoding="utf-8")
    assert '<scheme name="real world"/>' in text
    assert "<delay value=\"50\"/>" in text
