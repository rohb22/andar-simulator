"""Run `sumo` headlessly, collecting the four output files and warning counts.

The runner is deliberately a thin, explicit wrapper: it builds one command line
(exactly the flag list in docs/tasks/phase-1.md Task 1.7), runs it to completion
in a subprocess and reports where the outputs landed, the exit code, and how
many teleport / collision warnings SUMO printed. Turning those files into
per-approach metrics is Task 1.8 (`app.sim.metrics`).

The warning counts are not decoration: AGENTS.md §13 requires every simulation
change to check for teleports and collisions, so they are captured here for
every run and carried through the pipeline instead of being left in a log.

`sumo` is always resolved through `app.sim.binaries`; never call it by bare
name (execution rules in docs/tasks/phase-1.md).
"""

import subprocess
from dataclasses import dataclass
from pathlib import Path

from app import config
from app.sim.binaries import NO_WINDOW, find_binary

# stderr fragments SUMO uses for the two warnings AGENTS.md §13 says to check.
_TELEPORT_MARKER = "Teleporting vehicle"
_COLLISION_MARKER = "collision"

# Last N characters of stderr kept for error messages (Task 1.7).
_STDERR_TAIL_CHARS = 2000

# Output option name -> file name written inside `out_dir`.
_OUTPUT_FILES = {
    "tripinfo": "tripinfo.xml",
    "queue": "queue.xml",
    "vehroute": "vehroute.xml",
    "stats": "stats.xml",
}


class SimRunError(Exception):
    """`sumo` exited nonzero, so the run produced no trustworthy results.

    `stderr_tail` keeps the end of stderr so callers (and later the Phase 3 API,
    as error code `SUMO_FAILED`) can show SUMO's real message.
    """

    def __init__(self, returncode: int, stderr_tail: str):
        self.returncode = returncode
        self.stderr_tail = stderr_tail
        detail = stderr_tail.strip() or "(sumo printed nothing on stderr)"
        super().__init__(f"sumo failed with exit code {returncode}: {detail}")


@dataclass(frozen=True)
class SimOutput:
    """Result of one SUMO run: where its outputs are and what it complained about.

    `paths` maps the output names in `_OUTPUT_FILES` ("tripinfo", "queue",
    "vehroute", "stats") to the files SUMO wrote. `teleports` and `collisions`
    are line counts from stderr, so they are 0 for a clean run.
    """

    paths: dict[str, Path]
    returncode: int
    teleports: int
    collisions: int
    stderr_tail: str


class SimRunner:
    """Runs `sumo` once per call; deterministic because `seed` is explicit."""

    def run(
        self,
        net_path: Path,
        routes_path: Path,
        additional_paths: list[Path],
        out_dir: Path,
        seed: int,
        begin_s: int,
        end_s: int,
    ) -> SimOutput:
        """Simulate `routes_path` on `net_path` from `begin_s` to `end_s`.

        `additional_paths` holds extra XML files SUMO must load (for this repo
        usually just `vtypes.add.xml`); they are joined with commas into one
        `--additional-files` value. All four output files are written into
        `out_dir`, which is created if needed.

        Raises `SimRunError` when SUMO exits nonzero; a zero exit code is
        returned in `SimOutput.returncode` so callers can assert on it.
        """
        net_path = Path(net_path)
        routes_path = Path(routes_path)
        out_dir = Path(out_dir)

        out_dir.mkdir(parents=True, exist_ok=True)
        paths = {name: out_dir / file_name for name, file_name in _OUTPUT_FILES.items()}

        command = [
            find_binary("sumo"),
            "--net-file",
            str(net_path),
            "--route-files",
            str(routes_path),
        ]
        # SUMO rejects an empty --additional-files value, so the flag is only
        # added when there is something to load. The Task 1.7 test always has
        # vtypes, so the exercised command includes it.
        if additional_paths:
            command += [
                "--additional-files",
                ",".join(str(Path(path)) for path in additional_paths),
            ]
        command += [
            "--begin",
            str(begin_s),
            "--end",
            str(end_s),
            "--seed",
            str(seed),
            "--step-length",
            "1",
            "--tripinfo-output",
            str(paths["tripinfo"]),
            "--queue-output",
            str(paths["queue"]),
            "--queue-output.period",
            str(config.QUEUE_OUTPUT_PERIOD_S),
            "--vehroute-output",
            str(paths["vehroute"]),
            "--statistic-output",
            str(paths["stats"]),
            "--time-to-teleport",
            "300",
            "--collision.action",
            "warn",
            "--collision.check-junctions",
            "--no-step-log",
            "--duration-log.statistics",
        ]

        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=NO_WINDOW,
        )
        stderr_tail = result.stderr[-_STDERR_TAIL_CHARS:]
        if result.returncode != 0:
            raise SimRunError(result.returncode, stderr_tail)

        lines = result.stderr.splitlines()
        return SimOutput(
            paths=paths,
            returncode=result.returncode,
            teleports=sum(1 for line in lines if _TELEPORT_MARKER in line),
            collisions=sum(1 for line in lines if _COLLISION_MARKER in line),
            stderr_tail=stderr_tail,
        )
