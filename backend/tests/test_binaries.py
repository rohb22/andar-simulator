"""Task 1.1: the SUMO binary must resolve and run."""

import subprocess

from app.sim.binaries import find_binary, sumo_version


def test_find_binary_sumo_runs_version() -> None:
    path = find_binary("sumo")
    result = subprocess.run(
        [path, "--version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    assert result.returncode == 0, f"sumo --version failed: {result.stderr[-2000:]}"
    assert "SUMO" in result.stdout
    assert sumo_version() == result.stdout.splitlines()[0].strip()
