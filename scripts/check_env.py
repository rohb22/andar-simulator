"""Check that Python and SUMO are usable. Run from the repo root:

    .venv\\Scripts\\python.exe scripts\\check_env.py
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.config import MIN_SUMO_VERSION, PROFILE  # noqa: E402
from app.sim.binaries import find_binary, sumo_version  # noqa: E402

MIN_PYTHON = (3, 11)


def _version_tuple(text: str) -> tuple[int, ...]:
    """Extract the first ``X.Y`` style version from free text."""
    match = re.search(r"(\d+)\.(\d+)", text)
    if not match:
        raise ValueError(f"no version number found in {text!r}")
    return tuple(int(part) for part in match.groups())


def main() -> int:
    """Print environment facts; return 0 when everything checks out."""
    python_text = sys.version.split()[0]
    print(f"Python: {python_text} ({sys.executable})")
    if sys.version_info < MIN_PYTHON:
        print(
            f"FAIL: Python {'.'.join(str(p) for p in MIN_PYTHON)}+ required, "
            f"found {python_text}",
            file=sys.stderr,
        )
        return 1

    try:
        sumo_path = find_binary("sumo")
        version_line = sumo_version()
        netconvert_path = find_binary("netconvert")
    except Exception as exc:  # noqa: BLE001 - report any resolution failure plainly
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    print(f"sumo binary: {sumo_path}")
    print(f"netconvert binary: {netconvert_path}")
    print(f"SUMO version: {version_line}")
    print(f"Simulation profile: {PROFILE}")

    try:
        if _version_tuple(version_line) < _version_tuple(MIN_SUMO_VERSION):
            print(
                f"FAIL: SUMO {MIN_SUMO_VERSION}+ required, found {version_line}",
                file=sys.stderr,
            )
            return 1
    except ValueError as exc:
        print(f"FAIL: could not read the SUMO version: {exc}", file=sys.stderr)
        return 1

    try:
        import sumolib

        print(f"sumolib: {getattr(sumolib, '__version__', 'unknown')}")
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL: could not import sumolib: {exc}", file=sys.stderr)
        return 1

    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
