# Modeling Assumptions — ANDAR Simulator

Every assumption the simulation relies on, with status. Update this file
whenever an assumption changes (AGENTS §13). Statuses:

- **[AGENTS]** — stated in `AGENTS.md`; binding project scope.
- **[GUESS]** — placeholder value; replace with a measured/cited figure and
  record the source here.
- **[DECISION]** — a planner choice (simplest thing that satisfies AGENTS.md);
  change only with human approval if it materially changes results.

## Scope assumptions (from AGENTS.md)

| # | Assumption | Status | Reasoning |
|---|---|---|---|
| A1 | One intersection = one project. No city-wide simulation. | [AGENTS] | §1 |
| A2 | Lane-based SUMO model only. Motorcycles/tricycles/e-bikes queue like cars; no filtering/lane-sharing/sublane. Stated in the UI too. | [AGENTS] | §1/§6 |
| A3 | One typical day of counts; **no** day-of-week or holiday logic. | [AGENTS] | §1 |
| A4 | No PH-specific driving quirks; no custom behavior tuning. | [AGENTS] | §1 |
| A5 | No reinforcement learning. Webster + bounded search only. | [AGENTS] | §14 |
| A6 | Enforcer plans and signal timings are **simulated estimates**, labeled everywhere; printable output provided. | [AGENTS] | §9 |
| A7 | Demand is never invented: `no_data` periods refuse to optimize; any default used is labeled "assumed". | [AGENTS] | §7 |
| A8 | Results gate on GEH vs uploaded counts; non-matching results are not presented as trustworthy. | [AGENTS] | §10 |
| A9 | Free deployment only; compute capped; runs cached by (network, demand, plan, seed) hash. | [AGENTS] | §11 |

## Vehicle types

| # | Assumption | Status | Reasoning |
|---|---|---|---|
| V1 | Dimensions/weights per class: car 4.5×1.8, suv 4.8×1.9, jeepney 7.5×2.0, bus 12.0×2.5, truck 8.0×2.4, motorcycle 2.1×0.8, tricycle 2.6×1.2, ebike 2.0×0.8 | [GUESS] | Starting values from AGENTS §6 (itself GUESS); replace with cited PH figures |
| V2 | Dynamics: car/suv/motorcycle maxSpeed 16.67 m/s (60 km/h); jeepney/bus/truck 13.89 (50); tricycle 8.33 (30); ebike 6.94 (25). Accels: car 2.6, moto 4.0, jeepney 1.3, bus 1.0, truck 1.3, trike 1.8, ebike 1.5 m/s². minGap 2.5 m (4-wheelers) / 1.5 m (2-3-wheelers). | [GUESS] | Planner values for PH urban traffic; whole set lives in `backend/app/vehicle_params.py` |
| V3 | vClass mapping: car/suv/jeepney → `passenger`; bus → `bus`; truck → `truck`; motorcycle → `motorcycle`; tricycle/ebike → `moped`, with automatic fallback remap to `passenger` (reported, never silent) if banned on any approach/exit edge. | [DECISION] | AGENTS §6 "verify" items; `passenger` for jeepney keeps permissions safe; Task 1.9 implements the check |
| V4 | Classes may be merged in uploads (e.g. car+suv as one `car` column); only classes present in the data are simulated. | [AGENTS] | §6 |

## Demand, periods, flows

| # | Assumption | Status | Reasoning |
|---|---|---|---|
| D1 | CSV schema exactly `intersection_id,approach,turn,time_start,time_end,vehicle_class,count`; one intersection_id per upload; U-turns not modeled (`--no-turnarounds` at import). | [DECISION] | §7 + planner; U excluded because counts use L/T/R only |
| D2 | Period boundaries default: AM Peak 07:00–09:00, Midday 11:00–14:00, PM Peak 17:00–19:00, Night 22:00–06:00 (wraps midnight). A bin belongs to a period when >50% of its minutes overlap; bins outside any period are reported as unassigned, not dropped silently. | [GUESS] | Needs human confirmation (OPEN_QUESTIONS #2) |
| D3 | Partial movement gaps (a turn/class with no rows in a covered bin) are treated as count 0 and listed as `assumed_zero`, surfaced in the UI. Entire periods with no data are `no_data` and refused. | [DECISION] | Honesty rule: label approximations, never silently invent |
| D4 | Evaluation window = 300 s warm-up + 1800 s capped slice at the period's average rates; metrics counted only from `depart >= warmup`. Reported metrics describe that slice. | [DECISION] | §11 compute cap; comparability before/after |
| D5 | Fixed seeds [3, 7, 11]; every candidate scored across seeds; mean and variance reported. | [AGENTS] | §7 |
| D6 | Vehicles insert at the start of the approach edge at rest (SUMO defaults). | [DECISION] | Standard model; simple; effect is symmetric across candidates |
| D7 | Flows use explicit two-edge routes (approach → exit), so counts map 1:1 to simulated turns; no router is used. | [DECISION] | Determinism + cacheability |
| D8 | The realistic ANDAR count data is SIMPLE (total vehicles per time bin, possibly per approach) with no turn/class breakdown; it is a first-class input. The full AGENTS §7 format stays supported. | [DECISION] | Stated by the human 2026-12-07; AGENTS §7 allows labeled defaults for missing dimensions |
| D9 | Missing turn breakdown → assumed split T 70% / R 15% / L 15%, user-editable per upload, reported in results and plan text. At junctions where a movement does not exist (e.g. a T-junction's stem has no through turn), the split is restricted to the existing movements, the share is redistributed proportionally, and it is reported as `turn_split_adjusted` with per-approach values — totals exact, never a fabricated movement. | [GUESS] | Needed to route any vehicle at all; OPEN_QUESTIONS #16 |
| D10 | Missing class breakdown → all counted vehicles simulated as `car` by default; optional PH mix toggle (car .40, motorcycle .35, jeepney .10, truck .03, tricycle .03, suv .05, bus .02, ebike .02) is OFF by default. | [GUESS] | Inventing a mix silently is worse; mix values pending citation |
| D11 | No approach column → totals split evenly across the junction's approaches. | [GUESS] | Simplest neutral default; labeled in UI |
| D12 | Simple counts are read as VEHICLES PER BIN by default; an upload may declare `counts_unit: "vph"` (hourly rates), converted to vehicles-per-bin and labeled. Header aliases (`vehicles`, `volume`, `start`…) resolve automatically and are reported; per-lane rows (same approach + exact window) are summed. | [DECISION] | Demo-day data is unseen (OPEN_QUESTIONS #3) — load what they bring, label everything |

## Control and optimization

| # | Assumption | Status | Reasoning |
|---|---|---|---|
| C1 | Control plans are **single-approach phases**: one phase per approach (one `from_edge`), all its real turns green together; the cycle is split across the K phases. Safety by construction: one approach green at a time ⇒ no opposing green movement, so turns (including lefts) cannot conflict. Diagonal/unlabelled arms are their own phases (`"Arm <edge>"` until renamed). Capacity note: single-approach phasing halves capacity vs two-approach phasing, so Webster may report `saturated` — surfaced honestly, never hidden. **Grouped (multi-approach) phases are explicitly NOT supported and will not be added:** a group phase only works if drivers obey "go but don't turn", which does not happen in PH field practice (human, 2026-12-08) — the executable instruction must stay "only one direction moves". At busy junctions the product therefore reports infeasibility / no-improvement instead of offering a grouped scheme. **Field reality: drivers do not reliably yield on permissive movements, so plans never rely on yielding: every phase grants all of its approach's turns with priority green (`G`); permissive-left logic (`g`) is not used as a control strategy.** | [DECISION] | Opposing turns would block/conflict otherwise; enforcer plans read "Hold <approach> n seconds"; AGENTS §9/§15 |
| C2 | Enforcer control is **simulated as a traffic light with one green phase per approach** (the phase plan's hold times; junction converted to `traffic_light` in a variant net). Field execution by a person is approximated by signal discipline. | [DECISION] | The only way to simulate officer control with standard SUMO; labeled in plan text |
| C3 | "Before" scenario: signalized → the imported OSM signal program unchanged; unsignalized → junction as-is (priority/unregulated). | [DECISION] | §9.3 "existing timing or a default" |
| C4 | Webster parameters: lost time L = K×(yellow 3 s + all-red 1 s) for a K-phase plan (one interchange per single-approach phase; the legacy two-phase plan uses L = 8 s); free cycle C=(1.5L+5)/(1−Y) clamped to [45,240] s; **K-phase feasibility floor** C ≥ K×(min green 7 s + 4 s clearance) — each single-approach phase needs its own green *and* clearance, so a shorter cycle cannot serve K approaches (a free cycle is raised to the floor, an operator cycle below it is refused, never silently raised); min green 7 s; saturation flow 1800 pcu/h/lane. **Operator-fixed cycle:** the field workflow sets a target cycle (e.g. 180 s, possibly per period); then the cycle formula is skipped and the fixed cycle is split across phases by demand ratios (`cycle_source = "operator"`, labeled in results and plan text). Bounds apply to fixed cycles too. **Operator minimum hold:** the plan is also floored by `min_hold_s` (default 10 s, allowed 7–40 s) — the field floor an enforcer-timed phase needs — so every phase green is at least the hold and a low-demand cycle grows to K×(hold + clearance) instead of asking for a 7 s hold; results carry `constraints.binding` and the plan text a `Why:` sentence naming the bound that shaped the cycle. | [GUESS] | Textbook defaults + the ANDAR cycle-time practice (human, 2026-12-07); bounds need PH confirmation (OPEN_QUESTIONS #12); 10 s default is a field floor pending local confirmation |
| C5 | PCU: car 1.0, suv 1.0, jeepney 1.5, bus 2.5, truck 2.0, motorcycle 0.5, tricycle 0.75, ebike 0.5. | [GUESS] | §6 forbids inventing PCU silently — these are labeled placeholders; TODO: cite DPWH/local standard and update here |
| C6 | Objective: minimize `w1*avg_delay_s + w2*avg_queue_veh − w3*throughput_vph` with w1=1.0, w2=1.0, w3=0.05; weights stored with every result. | [GUESS] | §9 requires human confirmation (OPEN_QUESTIONS #1) |
| C7 | Queue metric: SUMO `--queue-output` lane `queueing_length` (m) / effective vehicle length 7.0 m → vehicles, aggregated per approach (mean and max). | [GUESS] | 7.0 m ≈ mean vehicle+gap; replace with demand-mix-weighted value later |
| C8 | Delay metric: mean `timeLoss` over completed vehicles (warm-up excluded); per-approach delay via tripinfo↔vehroute join. | [DECISION] | Standard, unambiguous |
| C9 | Throughput: completed vehicles scaled to veh/h over the eval window; inserted-vs-completed gap reported (gridlock indicator). | [DECISION] | §13 sanity checks |
| C10 | Search: grid over cycle (Webster ±20 s, step 10) × split factor {0.8…1.2}, ≤ 40 candidates, Webster plan always included. | [DECISION] | §9 bounded search; cap per §11 |
| C11 | GEH at the data's own granularity: per (approach, turn) for `full` data; per approach for `simple_approach`; intersection totals for `simple_intersection`. Observed rescaled to the eval window; ≥85% of compared values GEH<5 → "matches". | [DECISION] | §10 "most intervals" made concrete; per-turn GEH against assumed splits would only validate the assumption |
| C12 | **Explicit comparison baseline.** The "before" side is named with every result (`baseline.mode` / `description`, and a `Compared with:` line in the plan text). Default is **`unregulated`** — no signal and no officer — regardless of what the map says the junction is; a mapped `traffic_light` is rebuilt as `priority` in the optimizer's workdir for that run only. `imported` reproduces C3 (the net as imported, existing signal program intact); `entered` is the operator's own current greens over the derived phase plan (one green per phase, 1–120 s; cycle = greens + K×(yellow + all-red)). This replaces C3 as the default so a verdict can never say "the current control performs better" without stating what "current" was; C3 remains the exact behaviour of `imported`. | [DECISION] | Human decision 2026-12-08: verdicts must name the baseline; PH junctions usually have no signal, so "no control" is the honest default |

## Network import

| # | Assumption | Status | Reasoning |
|---|---|---|---|
| N1 | `netconvert` base options: `--geometry.remove --junctions.join --tls.discard-simple --tls.join --no-turnarounds`. | [DECISION] | Standard OSM cleanup; keeps dual-carriageway splitters joined |
| N2 | Pedestrians are **not modeled** (no sidewalks/crossings imported; no pedestrian phases in plans). | [DECISION] | Not in AGENTS scope; flagged OPEN_QUESTIONS #7 |
| N3 | Edits are a JSON ops list re-applied to the untouched plain-XML base; a failed apply never destroys the last valid net. | [DECISION] | §8 reproducibility |
| N4 | Approach labels N/E/S/W derive from travel bearing into the junction (traffic "comes from" that side); the UI shows a mapping step when CSV labels differ. | [DECISION] | §7 mapping requirement |
| N5 | bbox OSM fetch uses Overpass (free, rate-limited; area ≤ 0.5 km², retries with backoff); .osm.xml file upload is always available. | [DECISION] | Free + reliable fallback |
| N6 | Dev uses the installed native SUMO (`SUMO_HOME`); the Docker image (Task 5.1, 2026-12-07) uses **Ubuntu 26.04.1 LTS** + apt `sumo` **1.25.0** (`/usr/bin/sumo`, `/usr/bin/netconvert`), Python **3.14.4** in a venv, `sumolib`/`traci` still pip-pinned to **1.26.0**, `SUMO_HOME=/usr/share/sumo` (the `data/` tree is taken from the official `sumo-tools` package; installing it whole would drag a JRE via `jarwrapper`). Recorded dev version: Eclipse SUMO **1.26.0** (Task 1.1, 2026-11-29). Drift: container SUMO is **one minor behind** dev (1.25 vs 1.26) — on the Phase-1 fixture at seed 3 / 600 s both give 136 completed and 0 teleports, and `check_env.py` passes (1.25 ≥ `MIN_SUMO_VERSION` 1.19). Probed bases: Debian 13.8 trixie `python:3.13-slim`/`3.12-slim` and `ubuntu:24.04` all ship apt `sumo` 1.18.0 (too old); SUMO's OBS Debian repo has 1.29.0 but **amd64 only**, which would break the ARM Oracle VM, so plain apt on Ubuntu 26.04 was chosen. | [DECISION] | No paid binaries; ARM-safe image |
| N7 | Superseded by N9 for the workflow: the project's starting junction is auto-picked (most incoming edges) and is still user-correctable via API/UI, but the curated centre dots are what define the intersection. | [DECISION] | One-intersection scope |
| N8 | lon/lat for display: sumolib's converter (requires pyproj) is used when available; otherwise a pure-Python inverse of the net's own WGS84-UTM `projParameter` (validated ≤ 0.01 m on the fixture, Task 3.4); non-UTM projections raise loudly rather than inventing coordinates. netconvert OSM imports are always UTM, so the fallback covers the real use case. | [DECISION] | No heavy binary dependency; loud failure instead of silent wrongness |
| N9 | **Intersection curation**: a project's intersection = a set of centre junction nodes (multi-select — a long/merged intersection like the ANDAR PPO network is several joined nodes) plus per-edge roles (`entering` / `exiting` / `excluded`) and user names. Names become phase names and demand approach keys; excluded edges (driveways, service roads, store entrances) are never simulated, never green, never counted. Replaces the single-junction auto-pick and the compass heuristic for the workflow (compass labels remain only as naming fallback). Saving a changed arm set clears stored demand with a note. | [DECISION] | Human UX decision 2026-12-07: "click the dots, name the streets, exclude the junk" |
| N10 | **Field runtime profile** (installed app default): 2 seeds, 60 s warm-up, 900 s evaluation, 12 candidates, 2 worker cap. Development/tests use `ANDAR_PROFILE=thorough` (3 seeds, 300 s warm-up, 1,800 s evaluation, 40 candidates, 4 workers). The plan output is a simulated estimate; the shorter window is an explicit accuracy/portability trade-off, not a hidden change. | [DECISION] | Enforcer devices may be low-end; cold four-period runs must stay practical. Verified against the thorough profile on the soldiers sample; night differed by one cycle step (45 vs 55 s) and is flagged for field review. |

## Anything added later

Append new assumptions here — never edit history, and always mark status and
reasoning. Replace [GUESS] rows with cited sources as they are found.
