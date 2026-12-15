"""Build a SUMO network from OpenStreetMap data, and rebuild it from plain XML.

Two builds are used later in the pipeline:

* `build_from_osm` imports the OSM file and, in the same run, exports the
  plain `.nod/.edg/.con/.tll/.typ.xml` files. Those plain files are the
  editable base the network editor (AGENTS.md §8) will modify, so every edit
  can be replayed on top of a freshly imported network.
* `rebuild_from_plain` turns edited plain files back into a `.net.xml`.

`netconvert` is always resolved through `app.sim.binaries`; never call it by
bare name (execution rules in docs/tasks/phase-1.md).
"""

import subprocess
from pathlib import Path

from app import config
from app.sim.binaries import NO_WINDOW, find_binary

# Plain-XML files netconvert writes for `--plain-output-prefix <prefix>`.
PLAIN_SUFFIXES = ("nod", "edg", "con", "tll", "typ")


class SumoError(Exception):
    """A SUMO tool exited with an error, or printed a fatal `Error` line.

    `stderr_tail` keeps the end of stderr so callers (and later the API) can
    show the real netconvert message instead of a generic failure.
    """

    def __init__(self, returncode: int, stderr_tail: str):
        self.returncode = returncode
        self.stderr_tail = stderr_tail
        detail = stderr_tail.strip() or "(netconvert printed nothing on stderr)"
        super().__init__(f"netconvert failed with exit code {returncode}: {detail}")


def run_netconvert(args: list[str]) -> subprocess.CompletedProcess:
    """Run `netconvert` with `args` and return the completed process.

    Raises `SumoError` when netconvert exits nonzero, or when it prints a line
    starting with `Error` even though it exited 0 (that combination would
    otherwise hide a broken network behind a zero exit code).
    """
    command = [find_binary("netconvert"), *args]
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=NO_WINDOW,
    )

    # Last 2000 characters, as specified in docs/tasks/phase-1.md Task 1.3.
    stderr_tail = result.stderr[-2000:]
    fatal_line = any(
        line.startswith("Error") for line in result.stderr.splitlines()
    )
    if result.returncode != 0 or fatal_line:
        raise SumoError(result.returncode, stderr_tail)
    return result


def build_from_osm(osm_path: Path, net_dir: Path, plain_prefix: Path) -> Path:
    """Import `osm_path` into `<net_dir>/net.net.xml` and write plain XML.

    `plain_prefix` is a path prefix, not a file: netconvert produces
    `<plain_prefix>.nod.xml`, `.edg.xml`, `.con.xml`, `.tll.xml`, `.typ.xml`.
    Returns the path of the generated `.net.xml`.
    """
    osm_path = Path(osm_path)
    net_dir = Path(net_dir)
    plain_prefix = Path(plain_prefix)

    net_dir.mkdir(parents=True, exist_ok=True)
    plain_prefix.parent.mkdir(parents=True, exist_ok=True)

    net_path = net_dir / "net.net.xml"
    run_netconvert(
        [
            "--osm-files",
            str(osm_path),
            "--plain-output-prefix",
            str(plain_prefix),
            "-o",
            str(net_path),
            *config.NETCONVERT_BASE_OPTS,
        ]
    )
    return net_path


def rebuild_from_plain(plain_prefix: Path, out_net: Path) -> None:
    """Rebuild a `.net.xml` from the plain XML files at `plain_prefix`.

    `nod` and `edg` are required; `con` (connections) and `tll` (traffic-light
    logic) are skipped when missing, because a hand-edited or tiny network may
    legitimately have none.
    """
    plain_prefix = Path(plain_prefix)
    out_net = Path(out_net)
    out_net.parent.mkdir(parents=True, exist_ok=True)

    args = [
        "-n",
        f"{plain_prefix}.nod.xml",
        "-e",
        f"{plain_prefix}.edg.xml",
    ]
    con_path = Path(f"{plain_prefix}.con.xml")
    if con_path.exists():
        args += ["-x", str(con_path)]
    tll_path = Path(f"{plain_prefix}.tll.xml")
    if tll_path.exists():
        args += ["-i", str(tll_path)]
    args += ["-t", f"{plain_prefix}.typ.xml", "-o", str(out_net)]

    run_netconvert(args)
