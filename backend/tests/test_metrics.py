"""Tests for the SUMO output parsers and per-approach summary (Task 1.8).

The unit tests use tiny hand-written XML files whose expected numbers are
computed in the comments, so a parser bug fails with a readable mismatch
instead of depending on whatever a random simulation happened to do. The
integration test runs the committed fixture for 10 simulated minutes and checks
the summary against deliberately wide sanity bounds (AGENTS.md §13: proving the
pipeline works, not pinning SUMO's exact output).
"""

from pathlib import Path

import pytest

from app.demand.flows import build_flows, load_rows_naive
from app.sim.metrics import (
    parse_queue,
    parse_stats,
    parse_tripinfo,
    parse_vehroute,
    summarize,
)
from app.sim.network import load_net
from app.sim.run import SimRunner
from app.sim.vtypes import write_vtypes

# Committed fixture inputs, same wiring as Task 1.7 (test_run_sim.py).
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
DEMAND_CSV = FIXTURES_DIR / "demand_sample.csv"

# Recorded in Task 1.2: netconvert keeps the OSM junction id "1" (priority).
JUNCTION_ID = "1"
SEED = 3
BEGIN_S = 0
END_S = 600
EVAL_S = 600  # the fixture run has no warm-up: warmup + eval must fit END_S


def _write(tmp_path: Path, name: str, xml: str) -> Path:
    """Write an inline XML snippet as UTF-8 and return its path."""
    path = tmp_path / name
    path.write_text(xml, encoding="utf-8")
    return path


# depart=100 is warm-up and must be ignored; 300 and 500 count.
# avg_timeLoss = (10 + 20) / 2 = 15.0 s; avg_wait = (2 + 4) / 2 = 3.0 s.
TRIPINFO_XML = """<?xml version="1.0" encoding="UTF-8"?>
<tripinfos>
    <tripinfo id="v1" depart="100.00" duration="60.00" waitingTime="10.00" timeLoss="30.00"/>
    <tripinfo id="v2" depart="300.00" duration="50.00" waitingTime="2.00" timeLoss="10.00"/>
    <tripinfo id="v3" depart="500.00" duration="50.00" waitingTime="4.00" timeLoss="20.00"/>
</tripinfos>
"""

# warmup_s=300: v1 departs too early. Only (c, d) twice and (a, b) once remain.
VEHROUTE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<routes>
    <vehicle id="v1" depart="100.00"><route edges="a b"/></vehicle>
    <vehicle id="v2" depart="300.00"><route edges="c d"/></vehicle>
    <vehicle id="v3" depart="400.00"><route edges="c d"/></vehicle>
    <vehicle id="v4" depart="500.00"><route edges="a b"/></vehicle>
</routes>
"""

# warmup_s=10, effective_len_m=5.0. Timesteps counted: 10 and 20 (timestep 0 is
# warm-up). Internal lane ":12_0" is junction geometry and contributes nothing.
#   ts=10: edge 201 = 10/5 + 5/5 = 3.0 veh   (lanes 201_0, 201_1)
#   ts=20: edge 201 = 20/5       = 4.0 veh   (peak), edge 202 = 2.5/5 = 0.5 veh
#   edge 201: mean (3.0 + 4.0)/2 = 3.5, max 4.0
#   edge 202: mean (0.0 + 0.5)/2 = 0.25 (absent at ts=10 means it queued nothing)
QUEUE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<queue-export>
    <data timestep="0.00">
        <lanes>
            <lane id="201_0" queueing_time="1.00" queueing_length="100.00" queueing_length_experimental="100.00"/>
        </lanes>
    </data>
    <data timestep="10.00">
        <lanes>
            <lane id="201_0" queueing_time="1.00" queueing_length="10.00" queueing_length_experimental="10.00"/>
            <lane id="201_1" queueing_time="1.00" queueing_length="5.00" queueing_length_experimental="5.00"/>
            <lane id=":12_0" queueing_time="1.00" queueing_length="99.00" queueing_length_experimental="99.00"/>
        </lanes>
    </data>
    <data timestep="20.00">
        <lanes>
            <lane id="201_0" queueing_time="2.00" queueing_length="20.00" queueing_length_experimental="20.00"/>
            <lane id="202_0" queueing_time="1.00" queueing_length="2.50" queueing_length_experimental="2.50"/>
            <lane id=":12_0" queueing_time="2.00" queueing_length="99.00" queueing_length_experimental="99.00"/>
        </lanes>
    </data>
</queue-export>
"""

STATS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<statistics>
    <performance begin="0.00" end="600.00" duration="600.00"/>
    <vehicles loaded="12" inserted="10" running="1" waiting="0"/>
    <teleports total="2" jam="2" yield="0" wrongLane="0"/>
    <safety collisions="1" emergencyStops="0" emergencyBraking="0"/>
    <vehicleTripStatistics count="9" waitingTime="4.50" timeLoss="12.25"/>
</statistics>
"""


def test_parse_tripinfo_filters_warmup(tmp_path: Path) -> None:
    """Only trips departing at/after warm-up are averaged."""
    stats = parse_tripinfo(_write(tmp_path, "tripinfo.xml", TRIPINFO_XML), warmup_s=300)
    assert stats == {"n_completed": 2, "avg_timeLoss_s": 15.0, "avg_wait_s": 3.0}


def test_parse_vehroute_counts_pairs(tmp_path: Path) -> None:
    """Vehicles are grouped by (first edge, last edge) after warm-up."""
    counts = parse_vehroute(
        _write(tmp_path, "vehroute.xml", VEHROUTE_XML), warmup_s=300
    )
    assert counts == {("c", "d"): 2, ("a", "b"): 1}


def test_parse_queue_mean_and_peak_per_edge(tmp_path: Path) -> None:
    """Queue metres convert to vehicles and aggregate per edge over timesteps."""
    path = _write(tmp_path, "queue.xml", QUEUE_XML)
    queues = parse_queue(path, warmup_s=10, effective_len_m=5.0)
    assert queues == {
        "201": {"mean": 3.5, "max": 4.0},
        "202": {"mean": 0.25, "max": 0.5},
    }

    # A zero conversion factor would divide by zero; refuse it loudly instead.
    with pytest.raises(ValueError, match="effective_len_m"):
        parse_queue(path, warmup_s=10, effective_len_m=0.0)


def test_parse_stats_reads_counters(tmp_path: Path) -> None:
    """Run-wide counters come from SUMO's own statistics sections."""
    stats = parse_stats(_write(tmp_path, "stats.xml", STATS_XML))
    assert stats == {
        "inserted": 10,
        "running": 1,
        "teleports": 2,
        "collisions": 1,
        "meanWaitingTime": 4.5,
    }


def test_fixture_summary_is_sane(fixture_net: Path, tmp_path: Path) -> None:
    """Fixture network + sample demand → plausible per-approach metrics."""
    net = load_net(fixture_net)
    vtypes_path = write_vtypes(tmp_path / "vtypes.add.xml")
    routes_path = build_flows(
        net,
        JUNCTION_ID,
        load_rows_naive(DEMAND_CSV),
        tmp_path / "routes.rou.xml",
        begin_s=BEGIN_S,
        end_s=END_S,
    )

    output = SimRunner().run(
        net_path=fixture_net,
        routes_path=routes_path,
        additional_paths=[vtypes_path],
        out_dir=tmp_path / "run",
        seed=SEED,
        begin_s=BEGIN_S,
        end_s=END_S,
    )
    assert output.returncode == 0

    metrics = summarize(
        fixture_net,
        JUNCTION_ID,
        output.paths,
        warmup_s=0,
        eval_s=EVAL_S,
        end_s=END_S,
    )

    # Wide bounds: a clean run must show real delay and plausible throughput,
    # not the near-zero delay of an empty network or a gridlocked zero flow.
    assert 0 < metrics["avg_delay_s"] < 120, metrics
    assert 400 < metrics["throughput_vph"] < 1200, metrics

    # All four approaches of the fixture must be attributed a delay.
    assert set(metrics["avg_delay_per_approach"]) == {"N", "E", "S", "W"}, metrics
    for label, delay in metrics["avg_delay_per_approach"].items():
        assert 0 <= delay < 300, f"approach {label} delay {delay} s is implausible"

    # Queue and counter cross-checks: counts must line up with SUMO's totals.
    assert set(metrics["queue_per_approach"]) == {"N", "E", "S", "W"}, metrics
    assert metrics["avg_queue_veh"] >= 0
    assert metrics["max_queue_veh"] >= metrics["avg_queue_veh"]
    assert metrics["inserted"] >= metrics["completed"]
    assert metrics["teleports"] == 0, output.stderr_tail
    assert metrics["collisions"] == 0, output.stderr_tail

    # Task C.3: a curated intersection reports its kept arms only. Excluding the
    # west arm (204) removes it from every per-approach metric, and the queue
    # average is over the kept arms alone (no measured zero diluting it).
    narrowed = summarize(
        fixture_net,
        JUNCTION_ID,
        output.paths,
        warmup_s=0,
        eval_s=EVAL_S,
        end_s=END_S,
        kept_edges={"201", "202", "203", "-201", "-202", "-203"},
    )
    assert set(narrowed["queue_per_approach"]) == {"N", "E", "S"}, narrowed
    assert "W" not in narrowed["avg_delay_per_approach"], narrowed
    assert narrowed["avg_queue_veh"] == pytest.approx(
        sum(narrowed["queue_per_approach"].values()) / 3
    )
