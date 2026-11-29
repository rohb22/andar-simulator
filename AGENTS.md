# AGENTS.md

Instructions for AI coding agents working on this repo. Read fully before making changes.

## 1. Project summary

A web-based traffic simulator and scheme recommender built on **SUMO**, for city intersections in the Philippines.

Users can:
1. Select an area on a map and import its OpenStreetMap (OSM) data as a SUMO network.
2. Fix common OSM problems in a browser editor.
3. Upload traffic counts (vehicles per time bin, per approach and turn).
4. Run the simulation.
5. Get a **recommended traffic scheme per time-of-day period** (AM peak, midday, PM peak, night), including **human-executable plans for unsignalized intersections** that traffic enforcers can follow.

**Unit of work = one intersection (or a small cluster).** Do NOT build a city-wide simulation. Each intersection is its own project with its own network, counts, and optimization. Coordinated offsets for adjacent intersections (cluster mode) are optional and come last.

**Out of scope:** PH-specific driving quirks (motorcycle filtering, lane sharing, sublane behavior). Use SUMO's standard lane-based model. Do not add the sublane model or custom behavior tuning unless the human asks.

**Also out of scope (documented as future work):** day-of-week and holiday handling. The scheme is per time-of-day period only, based on one typical day of counts. Do not add day types, holiday calendars, or date-based logic unless the human asks. See `README.md`.

**Hard constraint: everything must be deployable for free.** See section 11.

## 2. Ground rules (read these first)

1. **Simulation core first, UI second.** Never build UI on top of an unverified simulation. The headless pipeline must work and be sanity-checked before the frontend depends on it.
2. **Keep it simple.** Prefer boring, well-known tools. No new framework or dependency without a stated reason in the commit message.
3. **No paid services.** No paid APIs, databases, or hosting. If something needs a paid tier, stop and ask.
4. **Don't fake results.** Placeholders and approximations must be labeled in code comments and in the UI. Never hardcode outputs to make a demo look good.
5. **Write tests for logic that can silently be wrong:** CSV to flows conversion, optimizer scoring, plan generation, Webster calculation.
6. **Small, verifiable steps.** After each step, run the code and show evidence it works (command output, generated file, screenshot). Do not stack five unverified features.
7. **Ask before big changes.** Changing the API contract, folder structure, or core data formats requires human confirmation.
8. **Don't touch what you weren't asked to touch.** No drive-by refactors.

## 3. Tech stack (default; deviate only with reason)

| Layer | Choice |
|---|---|
| Simulation | SUMO (`netconvert`, `sumo`, TraCI via `traci` / `sumolib`) |
| Backend | Python 3.11+, FastAPI |
| Job runner | `concurrent.futures` / `multiprocessing` (no Celery or Redis unless truly needed) |
| Frontend | React + TypeScript (Vite), MapLibre GL or Leaflet for the map |
| Storage | SQLite plus files on disk. No external database. |
| Optimizer | Python: Webster baseline, then search-based tuning (grid / random / Optuna) |
| Tests | pytest (backend), Vitest (frontend) |
| Packaging | One Docker image for the backend, containing SUMO |

Check that SUMO is installed and `SUMO_HOME` is set before doing anything. If not, stop and tell the user.

## 4. Repo structure

```
/
  AGENTS.md
  README.md
  Dockerfile
  backend/
    app/
      api/            # FastAPI routes
      sim/            # SUMO orchestration (build net, run sim, parse output)
      demand/         # CSV -> flows/routes
      optimize/       # Webster, search, scoring
      plans/          # Convert optimizer output to enforcer-readable plans
      models/         # Pydantic schemas
    tests/
  frontend/
    src/
      components/     # Map, Editor, Upload, Results, PlanView
      api/            # Typed API client (base URL from env var)
  data/
    projects/<project_id>/
      osm/ net/ demand/ runs/ results/
    demo/             # Pre-computed demo projects (see section 11)
  scripts/            # CLI entry points (run headless pipeline)
  docs/
    api.md            # API contract (source of truth)
    assumptions.md    # Every modeling assumption, with reasoning
```

## 5. Build order (follow this sequence)

**Phase 1: Headless core**
- Script: bounding box or OSM file in, `.net.xml` out (`netconvert` with sensible options).
- Define basic vehicle types (section 6). Run a short simulation. Verify in `sumo-gui` or via logged stats that vehicles enter, move, and exit.
- Output: queue length, delay, throughput per approach.

**Phase 2: Demand and optimization, headless**
- CSV to flows by time bin (section 7).
- Webster baseline per period.
- Search-based tuning of cycle length and green splits, scored by SUMO runs.
- Basic validation: simulated counts vs. uploaded counts (GEH statistic) as a sanity check.

**Phase 3: Backend API**
- Wrap the above in FastAPI. Long jobs run async with status polling.

**Phase 4: Frontend**
- Map and area selection, CSV upload, run controls, simulation results, network editor (section 8), plan view (section 9).

**Phase 5: Deployment and hardening**
- Dockerize, deploy free (section 11), test on 2-3 real intersections, build the pre-computed demo set, document assumptions.

## 6. Vehicle types

Use SUMO's standard lane-based model. Define the classes below in one `vtypes.add.xml`. The CSV `vehicle_class` values (section 7) must use these exact IDs.

| ID | Covers | SUMO vClass | Length x width (m) | Notes |
|---|---|---|---|---|
| `car` | sedan, hatchback | passenger | 4.5 x 1.8 | default vehicle |
| `suv` | SUV, pickup, van/AUV | passenger | 4.8 x 1.9 | slightly longer than `car` |
| `jeepney` | traditional and modern jeepney | bus or passenger (verify) | 7.5 x 2.0 | slower acceleration |
| `bus` | city and provincial bus | bus | 12.0 x 2.5 | long, slow acceleration |
| `truck` | light and heavy trucks | truck | 8.0 x 2.4 | slow acceleration |
| `motorcycle` | motorcycle, scooter | motorcycle | 2.1 x 0.8 | fast acceleration |
| `tricycle` | motorized tricycle | custom (verify) | 2.6 x 1.2 | slow, wider than a motorcycle |
| `ebike` | e-bike, e-trike | moped or custom (verify) | 2.0 x 0.8 | slow top speed |

All dimensions above are **GUESS** starting values. Replace them with measured or cited figures where possible and record the source in `docs/assumptions.md`.

Rules:
- **Lane-based model only.** Every class occupies a full lane position in the standard model, so motorcycles, tricycles and e-bikes will queue like cars. This is accepted for this project. State it in the UI and in `docs/assumptions.md` so nobody assumes it models motorcycle filtering.
- **Check road permissions.** Some SUMO vClasses (e.g. moped, bicycle, custom) can be banned from edges by default, depending on OSM tags. After import, verify every defined class is actually allowed on the edges of the intersection, otherwise vehicles will fail to route. If needed, adjust `netconvert` permissions or map the class to a permitted vClass.
- **Merging is allowed.** If the client's counts do not separate `car` and `suv`, accept a single `car` column. Do not require every class in every upload. Only define the classes that appear in the data.
- **Slow vehicles matter.** Jeepneys, buses, trucks, tricycles and e-bikes reduce the capacity of the lane they use, so their counts must be kept separate in the simulation rather than lumped into "cars".
- **PCU weights:** if the objective or Webster calculation uses passenger car units, use values from a cited local or standard source. Do not invent them. Record the source in `docs/assumptions.md`.
- Keep all vehicle parameters in one config file. Never scatter magic numbers.

## 7. Demand input format

CSV upload, one row per approach, turn, and time bin:

```
intersection_id,approach,turn,time_start,time_end,vehicle_class,count
```

- `time_start` / `time_end`: time of day (e.g. `07:00`, `08:00`), representing a typical day. There is no date column.
- `approach`: compass direction or edge ID (provide a mapping step the user can review).
- `turn`: `L`, `T`, `R`.
- `vehicle_class`: one of `car`, `suv`, `jeepney`, `bus`, `truck`, `motorcycle`, `tricycle`, `ebike` (must match a defined vType).
- Validate on upload: missing columns, negative counts, overlapping time bins, unknown classes. Return clear, specific error messages.
- Convert counts to SUMO flows per time bin. Use fixed seeds for reproducibility, and evaluate each candidate across several seeds (report the mean and variance).

If data is missing for an intersection or period, **stop and ask**. Do not silently invent demand. If defaults are used, label them "assumed" in the UI.

## 8. Network editor scope

Support only these edits (do not attempt full netedit parity):
- Lane count per edge
- Speed limit per edge
- One-way toggle
- Turn permissions per lane/connection
- Junction type: signalized / priority / unregulated

Every edit must be reproducible: store edits as a list of operations on top of the raw OSM-derived network, so the base can be regenerated and edits re-applied. Validate the network after edits (`netconvert` or a `sumo` dry run) and report errors in plain language.

## 9. Optimization and plan output

**Objective** defaults to minimizing:
`score = w1 * avg_delay + w2 * avg_queue + w3 * (-throughput)`
Confirm the weights with the human. Store the chosen objective with every result.

Per intersection, per time period:
1. Webster baseline.
2. Search-based tuning around the baseline (bounded cycle length, minimum green, yellow/all-red constraints).
3. Compare against a "before" scenario (existing timing or a default).
4. Report before/after metrics with variance across seeds.

**Plan output must be human-executable.** For signalized intersections, output signal timing. For unsignalized intersections, output an enforcer plan, for example:

```
Intersection: <name>
Period: 07:00-09:00 (AM Peak)
  Phase 1: Hold North-South traffic 40 seconds (left turns allowed)
  Phase 2: Hold East-West traffic 25 seconds
  Cycle: 65 seconds + 3 seconds clearance per change
Expected: avg delay 38s -> 24s (simulated)
```

Rules:
- Enforce realistic constraints: minimum green, clearance time, maximum cycle length.
- Always label results as **simulated estimates**.
- Provide a printable or PDF export of plans.

## 10. Validation

- Implement the **GEH statistic** to compare simulated vs. observed counts (GEH < 5 for most intervals is the usual target).
- Show validation status per intersection in the UI: "matches counts / does not match / no data".
- Do not present results as trustworthy when the simulation does not reproduce the uploaded counts.

## 11. Free deployment (hard requirement)

Target architecture, all free:

- **Frontend:** static build on Cloudflare Pages (or Vercel/Netlify). The API base URL comes from an environment variable.
- **Backend:** one Docker image (FastAPI + SUMO). Run it on one of:
  1. Oracle Cloud Always Free VM (preferred; enough CPU/RAM for parallel runs), or
  2. a team laptop or school PC exposed through a free Cloudflare Tunnel.
- **Do not target** tiny free container tiers (about 0.1 vCPU / 512 MB, auto-sleep). They cannot run SUMO optimization.

Design rules that follow from this:
- **No paid or external database.** SQLite plus files in a mounted folder.
- **Cap compute:** limit simulation length (e.g. 15-30 simulated minutes plus warm-up), optimizer iterations, and parallel workers, all set in config. Detect CPU count and never exceed it.
- **Cache** simulation results by hash of (network, demand, signal plan, seed) to avoid repeating runs.
- **Pre-computed demo mode:** ship 2-3 fully computed demo projects in `data/demo/` so the web app can show real results even if the backend is offline or asleep. The frontend must work in read-only mode against these files.
- **Graceful failure:** if the backend is unreachable, the UI shows a clear message and falls back to demo mode, not a blank screen.
- Secrets and URLs come from environment variables, never committed.
- Document the exact deploy steps in `README.md` and verify them from a clean machine.

## 12. API contract

`docs/api.md` is the source of truth. Update it **before** changing endpoints. Use typed schemas on both ends (Pydantic and TypeScript types). Minimum endpoints:

- `POST /projects` create a project (intersection) from bbox or OSM file
- `GET /projects/{id}/network` network geometry for display
- `POST /projects/{id}/network/edits` apply edits
- `POST /projects/{id}/demand` upload CSV (validated)
- `POST /projects/{id}/simulate` run a simulation (async job)
- `POST /projects/{id}/optimize` run optimization per period (async job)
- `GET /jobs/{job_id}` status and progress
- `GET /projects/{id}/plans` recommended schemes

## 13. Testing and definition of done

A task is done only when:
- The code runs end to end, with a real command shown in the output.
- Unit tests exist for parsing, conversion, scoring, and plan logic, and pass.
- No hardcoded paths, keys, or machine-specific settings.
- `docs/assumptions.md` is updated if any modeling assumption changed.
- `README.md` explains how to run the new piece.

Sanity checks on every sim change:
- Do vehicles enter, move, and exit? No permanent gridlock unless intended.
- Check SUMO warnings for teleports and collisions. Investigate, don't ignore.
- Are recommended timings within sane bounds?

## 14. Things to avoid

- A city-wide single simulation.
- Sublane or PH-quirk modeling (out of scope).
- Day-of-week or holiday logic (out of scope for now).
- Reinforcement learning (unnecessary and hard to defend). Stick to Webster plus search.
- Overbuilding the editor.
- Any paid service or dependency on a sleeping free-tier server for core functionality.
- Silent fallbacks that hide errors.
- Claiming optimality that has not been validated.
- Committing large generated files (nets, run outputs) to git. Keep them in `data/` and gitignore them, except the small `data/demo/` set.

## 15. When stuck or unsure

Stop and ask the human when:
- OSM geometry looks wrong or ambiguous (only a person who knows the real intersection can say).
- Demand data is missing, inconsistent, or implausible.
- A modeling choice would change results significantly (objective weights, period boundaries).
- A change would require a paid service.
- You are about to change the API contract, data formats, or folder structure.

State what you tried, what you observed, and the options you see. Do not guess silently.