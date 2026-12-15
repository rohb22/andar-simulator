"""Resolve SUMO executables without depending on PATH.

On many Windows installs (this repo's dev machine included) `sumo.exe` and
`netconvert.exe` are not on PATH, only `SUMO_HOME` is set. Every module that
needs to launch SUMO must go through `find_binary`; never call the bare names
(see the execution rules in docs/tasks/phase-1.md).
"""

import os
import shutil
import subprocess

# On Windows the packaged app is a windowed process; spawning a console child
# (sumo --version, netconvert, sumo) without this flashes a black cmd window.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def find_binary(name: str) -> str:
    """Return the full path of a SUMO binary such as ``"sumo"`` or ``"netconvert"``."""
    exe_name = name + (".exe" if os.name == "nt" else "")
    attempts: list[str] = []

    found = shutil.which(name)
    if found:
        return found
    attempts.append(f"PATH lookup for {exe_name!r} failed")

    sumo_home = os.environ.get("SUMO_HOME")
    if sumo_home:
        candidate = os.path.join(sumo_home, "bin", exe_name)
        if os.path.isfile(candidate):
            return candidate
        attempts.append(f"SUMO_HOME candidate {candidate!r} does not exist")
    else:
        attempts.append("SUMO_HOME environment variable is not set")

    raise RuntimeError(
        f"Could not locate SUMO binary {exe_name!r}. Attempts: "
        + "; ".join(attempts)
        + ". Install SUMO and set SUMO_HOME (AGENTS.md §3)."
    )


def sumo_version() -> str:
    """Return the first line of ``sumo --version``, e.g. ``Eclipse SUMO sumo 1.26.0``."""
    result = subprocess.run(
        [find_binary("sumo"), "--version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=NO_WINDOW,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"{find_binary('sumo')} --version failed with exit code {result.returncode}: "
            f"{result.stderr[-2000:]}"
        )

    lines = result.stdout.splitlines()
    if not lines or not lines[0].strip():
        raise RuntimeError("sumo --version printed no version line on stdout")
    return lines[0].strip()
