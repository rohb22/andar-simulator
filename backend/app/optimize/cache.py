"""SQLite run cache: never repeat an identical SUMO run (AGENTS.md §11).

The optimizer evaluates dozens of candidates across several seeds per period
(Tasks 2.7 and 2.13). Most of that is wasted work: a candidate plan and a seed
fully determine a run, so the metrics of a run that already happened can be
reused verbatim. AGENTS.md §11 states the rule as "cache simulation results by
hash of (network, demand, signal plan, seed)".

The identity of a run is therefore a **content** hash, not a filename:

* ``make_key`` hashes the BYTES of the network, then the routes (demand) file,
  then every additional file in list order (the additionals carry the signal
  program override). A missing additional file contributes ``b""`` — e.g. the
  "before" scenario has no program file at all, and that must still be a stable
  key. A missing **net** or **routes** file raises: hashing "nothing" would
  produce a key that can match a different, accidental empty input.
* The seed and the end time are appended after the file bytes. Two runs of the
  same scenario on different seeds are different runs (SUMO is stochastic;
  AGENTS.md §7 requires several seeds), and a longer run is a different run too.

Only the payload is cached — the metrics dict from ``app.sim.metrics.summarize``,
stored as JSON. Scores are **not** cached: the evaluator recomputes them from
the weights in force (see `app.optimize.evaluate`), so changing the objective
never silently reuses a score computed with the old one.

Storage is one SQLite file (``data/cache.db`` by default, AGENTS.md §11: SQLite
plus files on disk, no external database):

    runs(key TEXT PRIMARY KEY, payload TEXT, created_at TEXT)

``key`` is the sha256 hex digest, ``payload`` the JSON of the metrics dict,
``created_at`` a UTC ISO-8601 timestamp. WAL mode is enabled so a reader (the
API, Phase 3) does not block an optimizer run writing results.

The interface is the one Task 2.10 duck-types in `evaluate_plan`::

    cache.key(net_path, routes_path, additional_paths, seed, end_s) -> str
    cache.get(key) -> dict | None
    cache.put(key, payload)

All paths are accepted as `str` or `Path`; files are read as bytes with an
explicit length prefix per field, so concatenation boundaries are unambiguous.
The connection is opened lazily on first use (creating the parent directory
then), so importing this module or constructing a cache has no side effects.
"""

import hashlib
import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from app import config

# Cache database file name inside config.DATA_DIR.
DEFAULT_DB_FILENAME = "cache.db"

# One row per distinct run; `created_at` is informational (never part of the key).
_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    key TEXT PRIMARY KEY,
    payload TEXT,
    created_at TEXT
)
"""

# Framing label lengths are implicit: every field is prefixed with its byte
# length, so ("ab", "c") and ("a", "bc") cannot hash the same.
_LENGTH_BYTES = 8


def _feed(hasher, data: bytes) -> None:
    """Absorb one length-prefixed field into `hasher`, in order."""
    hasher.update(len(data).to_bytes(_LENGTH_BYTES, "big"))
    hasher.update(data)


def _file_bytes(path, *, required: bool) -> bytes:
    """Bytes of `path`; ``b""`` when an optional (additional) file is missing."""
    try:
        return Path(path).read_bytes()
    except FileNotFoundError as error:
        if required:  # a run with no network/demand has no reproducible key
            raise FileNotFoundError(
                f"cannot build a run cache key: file not found: {error.filename}"
            ) from error
        return b""


def make_key(net_path, routes_path, additional_paths: list, seed, end_s) -> str:
    """sha256 hex digest identifying one SUMO run; same inputs → same key.

    Field order is fixed and is the key's contract: net bytes, routes bytes,
    each additional file's bytes in list order, then the seed and the end time.
    Empty/missing additional files contribute zero bytes, so the "before"
    scenario (no program file) has a stable key across calls.

    Raises `FileNotFoundError` when the net or routes file is missing — a key
    for a run whose demand does not exist would be a cache entry nobody can
    reproduce.
    """
    hasher = hashlib.sha256()
    _feed(hasher, _file_bytes(net_path, required=True))
    _feed(hasher, _file_bytes(routes_path, required=True))
    for additional_path in additional_paths:
        _feed(hasher, _file_bytes(additional_path, required=False))
    _feed(hasher, b"seed:" + str(int(seed)).encode("utf-8"))
    _feed(hasher, b"end_s:" + str(int(end_s)).encode("utf-8"))
    return hasher.hexdigest()


def _utc_now() -> str:
    """Timestamp for `created_at`: UTC, ISO-8601, second resolution."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class RunCache:
    """SQLite-backed store for one run's metrics, keyed by `make_key`.

    The connection is created on first use and reused; a lock serialises access
    because the optimizer may evaluate candidates from worker threads
    (AGENTS.md §11 caps the workers, but they still share one cache file).
    """

    def __init__(self, db_path=None):
        self.db_path = (
            Path(config.DATA_DIR) / DEFAULT_DB_FILENAME
            if db_path is None
            else Path(db_path)
        )
        self._connection: sqlite3.Connection | None = None
        self._lock = threading.Lock()

    # -- lifecycle ---------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        """Open (once) and initialise the database; caller must hold the lock."""
        if self._connection is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(
                str(self.db_path), check_same_thread=False, timeout=30.0
            )
            try:
                # WAL: concurrent readers (API) do not block the writer.
                connection.execute("PRAGMA journal_mode=WAL")
                connection.execute(_SCHEMA)
                connection.commit()
            except Exception:
                connection.close()
                raise
            self._connection = connection
        return self._connection

    def close(self) -> None:
        """Close the connection (tests, and a clean shutdown hook later)."""
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

    def __enter__(self) -> "RunCache":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    # -- Task 2.10's duck-typed interface ----------------------------------

    def key(self, net_path, routes_path, additional_paths, seed, end_s) -> str:
        """Key for this run; delegates to `make_key` (same contract)."""
        return make_key(net_path, routes_path, additional_paths, seed, end_s)

    def get(self, key: str) -> dict | None:
        """Return the stored metrics dict, or ``None`` on a miss."""
        with self._lock:
            row = self._connect().execute(
                "SELECT payload FROM runs WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return None
        payload = json.loads(row[0])
        if not isinstance(payload, dict):  # a non-object row is a corrupt cache
            raise ValueError(
                f"cache entry {key!r} does not hold a JSON object; "
                "delete data/cache.db and rerun"
            )
        return payload

    def put(self, key: str, payload: dict) -> None:
        """Store one run's metrics, replacing any earlier payload for `key`."""
        if not isinstance(payload, dict):
            raise TypeError(
                "cache payload must be a dict (the metrics of one run), "
                f"not {type(payload).__name__}"
            )
        # ensure_ascii=False keeps a rich payload readable in the file; JSON
        # floats round-trip exactly enough for the metrics we store.
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        with self._lock:
            connection = self._connect()
            with connection:
                connection.execute(
                    "INSERT OR REPLACE INTO runs (key, payload, created_at) "
                    "VALUES (?, ?, ?)",
                    (key, text, _utc_now()),
                )
