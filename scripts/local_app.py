"""Start ANDAR as one local application (field profile, no browser tab needed).

Run from the repo root:

    .venv\\Scripts\\python.exe scripts\\local_app.py

The backend serves the built frontend and the API from the same loopback origin,
so there is no CORS, no separate static server and no cloud account. If
``pywebview`` is installed it opens a normal Windows window; otherwise the
default browser is used.

For a packaged build the launcher sits next to ``frontend_dist/`` and the
bundled SUMO tree; set ``ANDAR_FRONTEND_DIST``/``ANDAR_SUMO_HOME`` through the
packaging script. The data folder defaults to::

    %LOCALAPPDATA%\\ANDAR\\data        (Windows)
    ~/.andar/data                      (elsewhere)
"""

from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

# The local build must be produced with VITE_API_URL empty so the React app calls
# the same origin. `npm run build:local` does that.
DEFAULT_DIST = REPO_ROOT / "frontend" / "dist"


def default_data_dir() -> Path:
    """Per-user data location, never inside the installation folder."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "ANDAR" / "data"
    return Path.home() / ".andar" / "data"


def free_port() -> int:
    """Ask the OS for an unused loopback port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_until_ready(url: str, timeout_s: float = 20.0) -> None:
    deadline = time.time() + timeout_s
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                if response.status == 200:
                    return
        except Exception as exc:  # noqa: BLE001 - retry until the deadline
            last_error = exc
        time.sleep(0.2)
    raise RuntimeError(f"the local backend did not answer {url}: {last_error}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run ANDAR as a local app")
    parser.add_argument(
        "--browser",
        action="store_true",
        help="open the default browser instead of a pywebview window",
    )
    parser.add_argument(
        "--dist",
        default=os.environ.get("ANDAR_FRONTEND_DIST", str(DEFAULT_DIST)),
        help="built frontend directory (default: frontend/dist)",
    )
    parser.add_argument(
        "--data",
        default=os.environ.get("ANDAR_DATA_DIR", str(default_data_dir())),
        help="project data directory (default: per-user local app data)",
    )
    args = parser.parse_args()

    dist = Path(args.dist).resolve()
    if not (dist / "index.html").is_file():
        print(
            f"Frontend build not found at {dist}.\n"
            "Run `npm run build:local` in frontend/ first.",
            file=sys.stderr,
        )
        return 1

    data = Path(args.data).resolve()
    data.mkdir(parents=True, exist_ok=True)

    # Set every import-time setting before app.main is imported.
    os.environ["ANDAR_PROFILE"] = os.environ.get("ANDAR_PROFILE", "field")
    os.environ["ANDAR_SERVE_FRONTEND"] = "1"
    os.environ["ANDAR_FRONTEND_DIST"] = str(dist)
    os.environ["ANDAR_DATA_DIR"] = str(data)
    if os.environ.get("ANDAR_SUMO_HOME"):
        os.environ["SUMO_HOME"] = os.environ["ANDAR_SUMO_HOME"]

    import uvicorn

    from app.main import app

    port = free_port()
    url = f"http://127.0.0.1:{port}/"
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="andar-local", daemon=True)
    thread.start()

    try:
        wait_until_ready(f"http://127.0.0.1:{port}/health")
        print(f"ANDAR local: {url}")
        print(f"Data folder: {data}")

        if not args.browser:
            try:
                import webview
            except ImportError:
                print("pywebview is not installed; opening the default browser instead.")
            else:
                webview.create_window(
                    "ANDAR — traffic plan",
                    url,
                    width=1400,
                    height=950,
                    min_size=(1000, 700),
                )
                webview.start()
                return 0

        webbrowser.open(url)
        print("Press Ctrl+C to close ANDAR.")
        try:
            while thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        return 0
    finally:
        server.should_exit = True
        thread.join(timeout=10)


if __name__ == "__main__":
    raise SystemExit(main())
