"""Integration test for the headless SUMO runner (Task 1.7).

Runs the committed fixture intersection for 10 simulated minutes with the
sample demand and asserts the run is clean: SUMO exits 0, writes all four
output files, completes a plausible number of vehicles, and reports no
teleports or collisions (AGENTS.md §13 — never assert these away, investigate
instead).
"""

from pathlib import Path
from xml.etree import ElementTree

from app.demand.flows import build_flows, load_rows_naive
from app.sim.network import load_net
from app.sim.run import SimRunner
from app.sim.vtypes import write_vtypes

# Committed fixture inputs (Tasks 1.2 and 1.6).
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
DEMAND_CSV = FIXTURES_DIR / "demand_sample.csv"

# Recorded in Task 1.2: netconvert keeps the OSM junction id "1" (priority).
JUNCTION_ID = "1"
SEED = 3
BEGIN_S = 0
END_S = 600

# 840 vph x 10 minutes ≈ 140 vehicles; the bounds leave room for vehicles still
# en route at `end_s` without accepting an empty or gridlocked run.
MIN_TRIPINFOS = 50
MAX_TRIPINFOS = 250


def test_fixture_simulates_cleanly(fixture_net: Path, tmp_path: Path) -> None:
    """Fixture network + sample demand → clean SUMO run with sane output."""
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

    # All four output files, addressed by the same keys Task 1.8 will parse.
    for key in ("tripinfo", "queue", "vehroute", "stats"):
        assert output.paths[key].is_file(), f"missing {key} output: {output.paths[key]}"

    tripinfo_root = ElementTree.parse(output.paths["tripinfo"]).getroot()
    completed = len(tripinfo_root.findall("tripinfo"))
    assert MIN_TRIPINFOS < completed < MAX_TRIPINFOS, (
        f"expected {MIN_TRIPINFOS} < completed vehicles < {MAX_TRIPINFOS}, "
        f"got {completed}; stderr tail:\n{output.stderr_tail}"
    )

    # AGENTS.md §13: teleports and collisions must be investigated, not ignored.
    assert output.teleports == 0, output.stderr_tail
    assert output.collisions == 0, output.stderr_tail
