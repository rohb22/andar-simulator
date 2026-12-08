"""The one module that owns every numeric constant in the backend.

AGENTS.md §6 and docs/PLAN.md §1.6: no other backend module may define numeric
constants. Values marked GUESS still need a cited source or human confirmation;
see `docs/assumptions.md`.
"""

from pathlib import Path

# Repo root: backend/app/config.py -> app -> backend -> repo root.
REPO_ROOT = Path(__file__).resolve().parents[2]
# Root of all project data (networks, demand, runs, results).
DATA_DIR = REPO_ROOT / "data"
# One sub-folder per intersection project.
PROJECTS_DIR = DATA_DIR / "projects"
# Committed pre-computed demo projects, served when the backend is offline (AGENTS §11).
DEMO_DIR = DATA_DIR / "demo"
# Scratch space for generated networks, runs and inspection output.
TMP_DIR = DATA_DIR / "tmp"

# Fixed seeds for reproducible runs; every candidate is evaluated on all of them (AGENTS §7).
SEEDS = [3, 7, 11]
# Warm-up time excluded from metrics, in simulated seconds (AGENTS §11).
WARMUP_S = 300
# Capped evaluation slice after warm-up, in simulated seconds (AGENTS §11).
EVAL_S = 1800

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
# compute budget (AGENTS §11: cap optimizer iterations; Task 2.7).
MAX_CANDIDATES = 40

# Hard cap on parallel SUMO workers (AGENTS §11: cap parallel workers, detect
# CPU count and never exceed it; Task 3.1). The API reports the effective
# value as max(1, min(os.cpu_count() - 1, MAX_WORKERS)).
MAX_WORKERS = 4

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
