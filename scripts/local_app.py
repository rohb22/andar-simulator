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
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

# The local build must be produced with VITE_API_URL empty so the React app calls
# the same origin. `npm run build:local` does that.
if getattr(sys, "frozen", False):
    BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    DEFAULT_DIST = BUNDLE_ROOT / "frontend_dist"
    DEFAULT_SUMO_HOME = BUNDLE_ROOT / "sumo"
else:
    DEFAULT_DIST = REPO_ROOT / "frontend" / "dist"
    DEFAULT_SUMO_HOME = None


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


def edge_binary() -> str | None:
    """Microsoft Edge's app mode gives a real window without Electron."""
    candidates = [
        os.environ.get("ANDAR_EDGE_PATH", ""),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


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


def log_path() -> Path:
    return default_data_dir().parent / "andar.log"


def _ensure_std_streams() -> None:
    """A --windowed PyInstaller exe has no stdout/stderr; send them to a log."""
    stream = None
    try:
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        stream = open(path, "a", encoding="utf-8", buffering=1)
    except OSError:
        stream = None
    if sys.stdout is None:
        sys.stdout = stream or open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = stream or open(os.devnull, "w", encoding="utf-8")


def _show_error(message: str) -> None:
    """Show a native error box; a windowed exe has no console to print to."""
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, "ANDAR could not start", 0x10)
    except Exception:  # noqa: BLE001 - best effort only
        pass


def _run() -> int:
    print("\n--- ANDAR start", time.strftime("%Y-%m-%d %H:%M:%S"), "---")
    print("frozen:", getattr(sys, "frozen", False), "exe:", sys.executable)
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
    print("dist:", dist, "data:", data, "sumo:", os.environ.get("ANDAR_SUMO_HOME"))

    # Set every import-time setting before app.main is imported.
    os.environ["ANDAR_PROFILE"] = os.environ.get("ANDAR_PROFILE", "field")
    os.environ["ANDAR_SERVE_FRONTEND"] = "1"
    os.environ["ANDAR_FRONTEND_DIST"] = str(dist)
    os.environ["ANDAR_DATA_DIR"] = str(data)
    if DEFAULT_SUMO_HOME is not None:
        os.environ.setdefault("ANDAR_SUMO_HOME", str(DEFAULT_SUMO_HOME))
    if os.environ.get("ANDAR_SUMO_HOME"):
        os.environ["SUMO_HOME"] = os.environ["ANDAR_SUMO_HOME"]

    import uvicorn

    from app.main import app

    # Port 8000 being busy (or any other single port) does not matter: ask the
    # OS for a free loopback port, and retry if another process grabs it in the
    # fraction of a second before uvicorn binds.
    server = None
    thread = None
    port = 0
    url = ""
    last_error: Exception | None = None
    for _attempt in range(6):
        candidate_port = free_port()
        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=candidate_port,
            log_level="warning",
            log_config=None,
        )
        candidate = uvicorn.Server(config)
        candidate_thread = threading.Thread(
            target=candidate.run, name="andar-local", daemon=True
        )
        candidate_thread.start()
        try:
            wait_until_ready(f"http://127.0.0.1:{candidate_port}/health")
        except Exception as exc:  # noqa: BLE001 - try another port
            last_error = exc
            candidate.should_exit = True
            candidate_thread.join(timeout=5)
            continue
        server = candidate
        thread = candidate_thread
        port = candidate_port
        url = f"http://127.0.0.1:{port}/"
        break
    if server is None or thread is None:
        raise RuntimeError(f"could not start the local server on a free port: {last_error}")

    try:
        print(f"ANDAR local: {url}")
        print(f"Data folder: {data}")

        if not args.browser:
            try:
                import webview
            except ImportError:
                webview = None
            if webview is not None:
                webview.create_window(
                    "ANDAR",
                    url,
                    width=1400,
                    height=950,
                    min_size=(1000, 700),
                    maximized=True,
                )
                webview.start()
                return 0

            edge = edge_binary()
            if edge is not None:
                print("Opening ANDAR in an Edge app window.")
                # A fresh profile per launch keeps the app window independent
                # from any Edge already running (including an older ANDAR
                # profile's background process). Reusing a profile lets Edge
                # hand the URL to the existing process and exit immediately,
                # which made this launcher stop the server under the open
                # window (ERR_CONNECTION_REFUSED).
                profiles = data.parent / "edge-profiles"
                profiles.mkdir(parents=True, exist_ok=True)
                profile = profiles / f"run-{os.getpid()}-{int(time.time() * 1000)}"
                profile.mkdir(parents=True, exist_ok=True)
                app = subprocess.Popen(
                    [
                        edge,
                        f"--app={url}",
                        f"--user-data-dir={profile}",
                        "--no-first-run",
                        "--no-default-browser-check",
                        "--disable-background-mode",
                        "--window-size=1400,950",
                        "--start-maximized",
                        "--disable-features=Translate",
                    ]
                )
                print("Edge app pid:", app.pid, "profile:", profile)
                app.wait()
                print("Edge app window closed; stopping server.")
                shutil.rmtree(profile, ignore_errors=True)
                return 0

            print("No app window is available; opening the default browser.")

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


def main() -> int:
    _ensure_std_streams()
    try:
        return _run()
    except BaseException as exc:  # noqa: BLE001 - show a windowed-app error box
        traceback.print_exc()
        _show_error(
            f"ANDAR could not start.\n\n{exc}\n\nLog file:\n{log_path()}"
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
