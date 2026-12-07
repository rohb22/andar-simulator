# ANDAR Simulator

A web-based traffic simulator and per-time-of-day scheme recommender for city
intersections in the Philippines, built on [SUMO](https://www.eclipse.org/sumo/).
You select an intersection on a map, import its OpenStreetMap data, upload
traffic counts per approach and turn, run the simulation, and get a recommended
traffic scheme for each period of the day (AM peak, midday, PM peak, night) —
including human-executable plans for unsignalized intersections that traffic
enforcers can follow. Every result it produces is a **simulated estimate**: it
is what the model predicts for the counts you uploaded, not a measurement of
the real intersection.

Working on the code? Read [`AGENTS.md`](AGENTS.md) first — it fixes the scope,
build order and definition of done. Phases 1–4 are complete: headless SUMO
core, demand validation + optimization + plan generation, the full FastAPI
contract, and the React frontend (create → edit → upload → optimize → plans,
with offline demo fallback). Phase 5 (Docker, demo set, free deployment) is
next.

## Prerequisites

- **SUMO** installed, with the `SUMO_HOME` environment variable pointing at the
  installation root. The code resolves `sumo` and `netconvert` through
  `SUMO_HOME`; it never calls them by bare name.
- **Python 3.11+**.

`scripts/check_env.py` verifies both before you run anything else.

## Setup

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.venv\Scripts\python.exe scripts\check_env.py
```

`check_env.py` prints the Python version, the resolved `sumo` / `netconvert`
paths and the SUMO version, and exits nonzero if anything is missing. The
pinned dependency set targets SUMO 1.26.0; older releases down to 1.19 may work
but are untested.

## Quick demo

The committed fixture is a generated 4-way intersection with sample counts, so
the whole Phase-1 pipeline runs without network access:

```powershell
.venv\Scripts\python.exe scripts\run_headless.py --osm backend\tests\fixtures\crossing.osm.xml --csv backend\tests\fixtures\demand_sample.csv --seconds 600 --out data\tmp\run1
```

The command builds the network, checks that every vehicle class may use it,
writes the demand flows, runs SUMO for 600 simulated seconds and prints a JSON
summary (completed trips, throughput, average delay and queue per approach,
teleports, collisions). Progress lines and warnings go to stderr; stdout is
just that JSON document.

Outputs land in `--out` (default `data\tmp\run1`):

| File | Content |
|---|---|
| `net/net.net.xml` | SUMO network built from the OSM file |
| `plain/base.{nod,edg,con,tll,typ}.xml` | editable plain-XML base (network editor, Phase 4) |
| `vtypes.add.xml` | the 8 vehicle types, with any permission remaps applied |
| `flows.rou.xml` | one flow per counted approach/turn/class |
| `tripinfo.xml`, `queue.xml`, `vehroute.xml`, `stats.xml` | raw SUMO outputs |
| `metrics.json` | the metrics dict, full precision |
| `run_report.txt` | readable run report: inputs, junction, permissions, metrics, sanity checks |

### Optimize per period (Phase 2)

```powershell
.venv\Scripts\python.exe scripts\optimize_headless.py --osm backend\tests\fixtures\crossing.osm.xml --csv backend\tests\fixtures\counts_full.csv --out data\tmp\opt1
```

For each time-of-day period with data: evaluates the "before" scenario (the
imported network as-is), computes a Webster two-phase baseline, searches
bounded cycle/split candidates scored by real SUMO runs across fixed seeds,
and prints before/after metrics with variance plus GEH validation. Results
are cached, so an identical re-run takes seconds. Two more committed sample
CSVs demonstrate the simple input formats: `demand_simple.csv`
(intersection totals per time bin) and `demand_simple_approach.csv` (totals
per approach) — for simple data every inferred dimension (turn split,
vehicle classes, approach split) is labeled and printed, never silent.
Add `--cycle 180` to honor an operator-set cycle time exactly and only
split it by demand. Periods with no data are refused, never filled.

Run the tests with:

```powershell
.venv\Scripts\python.exe -m pytest backend\tests -q
```

## Scope and limitations

- **One intersection at a time.** Each intersection is its own project with its
  own network, counts and optimization. Coordinated offsets for adjacent
  intersections are optional and come last.
- **One typical day, per time-of-day period.** Counts have no date column and
  the scheme is per period. Day-of-week and holiday handling are explicitly
  future work, not implemented.
- **Lane-based SUMO model only.** No sublane model and no Philippine-specific
  behavior (motorcycle filtering, lane sharing): every vehicle class occupies a
  full lane position, so motorcycles and tricycles queue like cars.
- **Simulated estimates.** Nothing here claims measured or optimal results;
  see `docs/assumptions.md` for every modelling assumption and its source.

## Documentation

- [`docs/PLAN.md`](docs/PLAN.md) — the project plan and architecture.
- [`docs/api.md`](docs/api.md) — API contract (source of truth for endpoints).
- [`docs/assumptions.md`](docs/assumptions.md) — every modelling assumption, with reasoning.
- [`docs/OPEN_QUESTIONS.md`](docs/OPEN_QUESTIONS.md) — decisions still waiting on a human.
- [`docs/tasks/`](docs/tasks/) — phase-by-phase task list and execution rules.

## Deployment

Filled in during Phase 5. The target (AGENTS.md §11) is a static frontend on a
free host plus one Docker image containing FastAPI and SUMO, run on a free VM
or a tunneled team machine, with SQLite on disk; this section will document the
exact steps once that is built and verified from a clean machine.
