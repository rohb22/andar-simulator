"""The one module that owns every numeric constant in the backend.

AGENTS.md §6 and docs/PLAN.md §1.6: no other backend module may define numeric
constants. Values marked GUESS still need a cited source or human confirmation;
see `docs/assumptions.md`.
"""

import os
from pathlib import Path

# Repo root: backend/app/config.py -> app -> backend -> repo root.
REPO_ROOT = Path(__file__).resolve().parents[2]
# Root of all project data (networks, demand, runs, results). The installed
# launcher sets ANDAR_DATA_DIR before importing the app; development keeps the
# repository's data/ tree when the variable is unset.
_DATA_OVERRIDE = os.environ.get("ANDAR_DATA_DIR", "").strip()
DATA_DIR = Path(_DATA_OVERRIDE) if _DATA_OVERRIDE else REPO_ROOT / "data"
# One sub-folder per intersection project.
PROJECTS_DIR = DATA_DIR / "projects"
# Committed pre-computed demo projects, served when the backend is offline (AGENTS §11).
DEMO_DIR = DATA_DIR / "demo"
# Scratch space for generated networks, runs and inspection output.
TMP_DIR = DATA_DIR / "tmp"

# --- Runtime profile --------------------------------------------------------
# The installed field app defaults to a smaller, faster simulation budget. The
# thorough profile stays available for development, tests and accuracy audits:
#
#     ANDAR_PROFILE=thorough  (or anything other than "field")
#
# Cache keys include the seed and end time, so switching profiles can never
# silently reuse a result measured under the other budget.
PROFILE_FIELD = "field"
PROFILE_THOROUGH = "thorough"
DEFAULT_PROFILE = PROFILE_FIELD


def profile_settings(name: str) -> dict:
    """The simulation budget for one profile name (pure; unit-tested).

    ``field`` is the enforcer-device default: two seeds, a 15-minute evaluation
    window and a bounded candidate search. ``thorough`` is the original
    development budget. An unknown name falls back to field rather than
    surprising a packaged app with the heavy profile.
    """
    if str(name).strip().lower() == PROFILE_THOROUGH:
        return {
            "seeds": [3, 7, 11],
            "warmup_s": 300,
            "eval_s": 1800,
            "max_candidates": 40,
            "max_workers": 4,
            "queue_output_period_s": 1,
        }
    return {
        "seeds": [3, 7],
        "warmup_s": 60,
        "eval_s": 900,
        "max_candidates": 12,
        "max_workers": 2,
        "queue_output_period_s": 5,
    }


PROFILE = os.environ.get("ANDAR_PROFILE", DEFAULT_PROFILE).strip().lower()
if PROFILE not in (PROFILE_FIELD, PROFILE_THOROUGH):
    PROFILE = PROFILE_FIELD
_PROFILE_SETTINGS = profile_settings(PROFILE)

# Fixed seeds for reproducible runs; every candidate is evaluated on all of them.
SEEDS = list(_PROFILE_SETTINGS["seeds"])
# Warm-up time excluded from metrics, in simulated seconds.
WARMUP_S = int(_PROFILE_SETTINGS["warmup_s"])
# Capped evaluation slice after warm-up, in simulated seconds.
EVAL_S = int(_PROFILE_SETTINGS["eval_s"])

# Yellow change interval, seconds. GUESS — see docs/assumptions.md.
YELLOW_S = 3.0
# All-red clearance interval, seconds. GUESS — see docs/assumptions.md.
ALL_RED_S = 1.0
# Minimum green time per phase, seconds. GUESS — see docs/assumptions.md.
MIN_GREEN_S = 7
# Default operator clamp: how long each direction is held, seconds. The field
# floor an enforcer-timed phase needs in practice; a lower Webster green is
# mathematically valid but not executable by a person waving traffic.
MIN_HOLD_S = 10
# Allowed operator range for that hold, seconds (7 s is the field floor,
# 40 s is the longest hold the tool accepts before a cycle no longer fits).
MIN_HOLD_MIN = 7
MIN_HOLD_MAX = 40
# Minimum cycle length, seconds. GUESS — see docs/assumptions.md.
MIN_CYCLE_S = 45
# Maximum cycle length, seconds. GUESS — see docs/assumptions.md.
# 240 (was 120, raised 2026-12-07) so operator-set long cycles fit
# (e.g. 180 s); see docs/OPEN_QUESTIONS.md #12.
MAX_CYCLE_S = 240
# Hard cap on optimizer candidates per period, so one period never exceeds the
# compute budget (Task 2.7).
MAX_CANDIDATES = int(_PROFILE_SETTINGS["max_candidates"])

# Hard cap on parallel SUMO workers. The API reports the effective value as
# max(1, min(os.cpu_count() - 1, MAX_WORKERS)).
MAX_WORKERS = int(_PROFILE_SETTINGS["max_workers"])
# Queue sampling cadence; field mode writes every 5 s to keep XML and I/O small.
QUEUE_OUTPUT_PERIOD_S = int(_PROFILE_SETTINGS["queue_output_period_s"])

# Overpass API endpoints used by the bbox route of POST /projects (Task 3.3),
# tried in this order: a busy mirror fails over to the next one. Free and
# key-less, but shared best-effort services with no uptime guarantee (AGENTS §11).
OVERPASS_MIRRORS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://api.openstreetmap.fr/api/interpreter",
]
# Largest bbox one project may cover, square kilometres (docs/api.md: this tool
# models ONE intersection, so a bigger box is rejected as AREA_TOO_LARGE).
OVERPASS_MAX_AREA_KM2 = 0.5
# Hard timeout per mirror, seconds. Three mirrors -> worst case stays under
# 90 s, so the browser request cannot hang for minutes (AGENTS §11: cap compute).
OVERPASS_TIMEOUT_S = 25
# Junction points returned by POST /projects: the chosen one plus alternatives.
JUNCTION_CANDIDATES_MAX = 5
# Incoming arms a node needs to count as an intersection; a dead end has 1 and
# can never be a target junction (Task 3.3).
JUNCTION_MIN_INCOMING = 2

# Time-of-day periods the scheme is optimized for: (id, label, start HH:MM,
# end HH:MM). Counts bins are assigned whole to the period overlapping most of
# the bin (docs/tasks/phase-2.md Task 2.2).
# GUESS boundaries — needs human confirmation (OPEN_QUESTIONS #2); night wraps midnight
PERIODS = [
    ("am_peak", "AM Peak", "07:00", "09:00"),
    ("midday", "Midday", "11:00", "14:00"),
    ("pm_peak", "PM Peak", "17:00", "19:00"),
    ("night", "Night", "22:00", "06:00"),
]

# Assumed turn split applied when the counts have no turn breakdown (Task 2.3).
# GUESS — no turn breakdown in simple counts; user-editable in the
# demand page (OPEN_QUESTIONS #16)
ASSUMED_TURN_SPLIT = {"T": 0.70, "R": 0.15, "L": 0.15}

# all counted vehicles simulated as 'car' by default; a PH mix would be an invented default
ASSUME_PH_MIX_DEFAULT = False

# GUESS sums to 1.00 — TODO: cite a PH source and update docs/assumptions.md (AGENTS §6)
PH_MIX_GUESS = {
    "car": 0.40,
    "suv": 0.05,
    "jeepney": 0.10,
    "bus": 0.02,
    "truck": 0.03,
    "motorcycle": 0.35,
    "tricycle": 0.03,
    "ebike": 0.02,
}

# Objective weights for avg delay, avg queue and -throughput (AGENTS §9).
# GUESS — needs human confirmation (docs/OPEN_QUESTIONS.md #1).
SCORE_WEIGHTS = {"w1": 1.0, "w2": 1.0, "w3": 0.05}

# Mean road space one queued vehicle occupies, metres; converts queue metres to
# vehicles. GUESS — see docs/assumptions.md.
EFFECTIVE_VEHICLE_LENGTH_M = 7.0

# netconvert options shared by every network build; documented in docs/assumptions.md.
NETCONVERT_BASE_OPTS = [
    "--geometry.remove",
    "--junctions.join",
    "--tls.discard-simple",
    "--tls.join",
    "--no-turnarounds",
]

# Oldest SUMO release the backend supports (docs/tasks/phase-1.md Task 1.1).
MIN_SUMO_VERSION = "1.19"


def ensure_dirs() -> None:
    """Create the data directories lazily, so importing this module has no side effects."""
    for path in (DATA_DIR, PROJECTS_DIR, DEMO_DIR, TMP_DIR):
        path.mkdir(parents=True, exist_ok=True)
