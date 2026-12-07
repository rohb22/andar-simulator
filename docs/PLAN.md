# ANDAR Simulator — Master Plan

Planning set for the ANDAR thesis simulator: a web-based traffic simulator and
**scheme recommender** (per time-of-day period) for Philippine city intersections,
built on SUMO. This tool is the thesis **turnover deliverable**; it is strictly
scoped by `AGENTS.md` in this repo. There is **no AI model** in this deliverable —
no reinforcement learning, no learned controller. Recommendations come from the
Webster formula plus a bounded search, scored by SUMO microsimulation. The
ANDAR Raspberry Pi controller and its PPO code (Desktop `andar-libsumo-ppo`) are
a **separate** deliverable and are out of scope here; the Desktop `Dashboard`
project is a style reference only (React + Vite, honest "simulated" labeling).

Documents in this set:

| File | Purpose |
|---|---|
| `docs/PLAN.md` | This file: architecture, data flow, phases, risks, execution rules |
| `docs/tasks/phase-1.md` … `phase-5.md` | Ordered task breakdowns (Phases 1–2 fully detailed) |
| `docs/api.md` | API contract — source of truth for endpoints (AGENTS §12) |
| `docs/assumptions.md` | Every modeling assumption, GUESSes labeled |
| `docs/OPEN_QUESTIONS.md` | Decisions needing a human; each has a recommended default |

---

## 1. How to execute this plan (for the coding agent that implements it)

1. Read `AGENTS.md` fully. It binds you. This plan never overrides it.
2. Execute **one task at a time, in order**, from the current phase file. Never
   start a task whose predecessors have not passed their Verify command.
3. For each task: create/edit **only** the files it lists. Run the Verify
   command. Compare against the Expected result. Paste the real output into the
   commit/PR notes — never claim a result you did not see.
4. If a Verify fails twice, or AGENTS §15 ("when stuck or unsure") applies,
   **stop and ask the human** with the exact command and output.
5. Commit after every task: `git commit -m "phase<N>: task <ID> <short name>"`.
   New dependency = state the reason in the commit message (AGENTS §2.2).
6. Numbers in `config.py` and `vehicle_params.py` are the only magic numbers in
   the backend. Never add a bare constant elsewhere.
7. Phases 1 and 2 must be fully green before Phase 3 starts. Phase 3 before 4. 4
   before 5. Never build UI on an unverified simulation (AGENTS §2.1).

---

## 2. Architecture and data flow (plain language)

```
        browser: React + TS (Vite)
        map/bbox select · network editor · CSV upload · results · plans
            │  REST (docs/api.md)                    static /demo JSON
            ▼                                        (read-only fallback)
┌─────────────────────────── FastAPI backend ─────────────────────────────┐
│ projects ── jobs (ThreadPoolExecutor) ── cache (SQLite)                 │
│                                                                         │
│ 1 NETWORK      2 DEMAND         3 SIMULATE           4 OPTIMIZE          │
│ OSM (file or   CSV counts →     SUMO runs →           Webster baseline   │
│ Overpass) →    validated       metrics per           → grid/random      │
│ netconvert →   counts.json      approach + GEH        candidates scored  │
│ net + plain    → flows with     (tripinfo, queue,     by SUMO runs →    │
│ XML (base)     embedded        vehroute)             best plan/period   │
│      ▲                                                        │         │
│      └── editor ops (JSON) re-applied to plain XML ──────────┘ 5 PLANS  │
│                                     signal timings + enforcer plans     │
└─────────────────────────────────────────────────────────────────────────┘
 storage: data/projects/<id>/{osm,net,demand,runs,results} + data/app.db (SQLite)
 deploy: one Docker image (FastAPI + SUMO) on Oracle Always Free VM
         (or a PC via free Cloudflare Tunnel); frontend static on Cloudflare Pages
```

**One intersection = one project.** Each project folder owns its OSM source, its
SUMO network, its counts, its runs, and its results.

**Network pipeline.** The user draws a small bounding box (or uploads an OSM XML
export). The backend fetches the OSM data (Overpass API — free — or the uploaded
file), saves the raw `.osm.xml`, and runs `netconvert` twice-purposefully: it
writes the final `.net.xml` **and** the "plain XML" files (`.nod/.edg/.con/.tll`).
The plain files are the *base network*. Browser edits are never applied
destructively: they are stored as a JSON list of operations, and every apply
rebuilds from the untouched base + the ops list, then re-runs `netconvert` to
validate. Rebuilding is therefore always reproducible (AGENTS §8).

**Demand pipeline.** The user uploads a counts CSV in one of two accepted
shapes. The `full` format (AGENTS §7) carries per-approach, per-turn,
per-class rows and is used whenever such data exists. The `simple` format —
expected to be the realistic case for the ANDAR data — is just
`time_start, time_end, count`, optionally with an `approach` column (counts
per approach) and an informational `location` column. Both are validated
strictly and stored as `counts.json`. For simple data, the missing dimensions
are filled by a **labeled assumption engine** (`docs/assumptions.md` D9–D12):
an assumed turn split (editable), an even split across approaches when there
is no approach column, and either "all counted vehicles simulated as cars"
(default) or an optional, clearly GUESS-labeled PH vehicle mix. Every
inferred dimension lands in an `assumptions` list that the UI displays and
the plan text repeats — never silent (AGENTS §7 "label them"). Counts are
still never invented at the period level: a period with no data is `no_data`
and the optimizer refuses to run for it (stop and ask). Flows are built per
period from the (real or expanded) rows as SUMO `<flow>` elements with an
embedded two-edge route (approach edge → exit edge), so no router step is
needed and every vehicle takes exactly the counted turn. Fixed seeds; every
candidate is evaluated across several seeds; mean and variance are reported.

**Simulation.** `sumo` runs headless with the project net, the vehicle types
file, the flows, and (for candidates) a `tlLogic` override file. Outputs:
`--tripinfo-output` (delay), `--queue-output` (queue per lane), `--vehroute-output`
(counts per approach-turn, joined to tripinfo for per-approach delay),
`--statistic-output` (cross-check). Teleports/collisions in stderr are counted
and surfaced — never ignored (AGENTS §13). Each run covers a warm-up plus a
capped evaluation window (default 5 + 30 simulated minutes) at the period's
average rates, so compute stays inside free-tier limits (AGENTS §11).

**Validation.** Simulated counts are compared to the uploaded counts with the
GEH statistic **at the data's own granularity**: per (approach, turn) for
full data, per approach for simple per-approach data, intersection totals
for the simplest data. (Per-turn GEH against assumed splits would only
validate the assumption itself, so it is not pretended.) Every plan carries
its validation status; the UI shows "matches counts / does not match / no
data" and never presents a non-matching result as trustworthy (AGENTS §10).

**Optimizer.** Per period: (1) a "before" run — existing OSM signal program if
signalized, or the junction as-is (priority/unregulated) if not; (2) a Webster
two-phase baseline; (3) a bounded grid search over cycle length and green split
with minimum-green / clearance / maximum-cycle constraints; each candidate
scored across seeds by
`score = w1*avg_delay + w2*avg_queue − w3*throughput` (weights confirmed by the
human, stored with every result). **Operator-fixed cycles:** the ANDAR field
workflow sets a target cycle time (e.g. 180 s, possibly different per
period); when given, the cycle formula is skipped and the fixed cycle is
split across the two phases by demand (`cycle_source = "operator"`,
labeled in results and plan text). Runs are cached by a hash of
(net, demand, plan, seed). The optimizer compares against "before" and reports
before/after with variance.

**Plans.** For signalized intersections: a signal timing table. For unsignalized
intersections: an enforcer plan in the AGENTS §9 format ("Hold North-South
traffic 40 seconds …"). Enforcer control is *simulated* as a two-phase signal
with the recommended hold times (documented assumption). Every plan text is
labeled "simulated estimate" and printable.

**Backend/API.** FastAPI wraps all of this. Long work (simulate/optimize) runs
as async jobs on a ThreadPoolExecutor sized from CPU count (capped), with
status polling (`queued → running → done/failed` + progress). State lives in
SQLite (`projects`, `jobs`, `cache` tables) plus project folders on disk. No
external database, no Celery/Redis, no paid anything.

**Frontend.** React + TypeScript + Vite, Leaflet map. Screens: create project
(bbox or file), network view, limited editor (the five AGENTS §8 ops), CSV
upload with clear error tables, run/optimize with progress, results with
before/after bars and GEH badge, plan view + print. If the backend is
unreachable, the app shows a banner and falls back to pre-computed demo
projects served as static JSON — read-only, never a blank screen.

**TraCI note:** v1 does not need TraCI. All runs are file-based (subprocess +
output parsing), which is deterministic, cacheable, and simpler. `sumolib` is
used for network inspection only.

---

## 3. Key design decisions (simplest thing that satisfies AGENTS.md)

| Decision | Reason |
|---|---|
| Use the installed native SUMO (`SUMO_HOME`); apt SUMO inside Docker | AGENTS §3 expects installed SUMO; avoids PATH issues via a small resolver module; no new Python-binary dependency |
| File-based SUMO runs, no TraCI, no duarouter | Deterministic + cacheable + simpler; embedded routes make turns exact |
| Two-phase scheme (NS / EW, permissive lefts) for optimization output | Matches the AGENTS §9 plan example; tractable for Webster; existing protected-left programs are simplified (documented, flagged in OPEN_QUESTIONS) |
| Two CSV demand formats; simple totals are first-class; missing dimensions filled by labeled, editable assumptions | The realistic ANDAR data is simple counts (no turn/class breakdown); AGENTS §7 allows labeled defaults; the full format stays supported for richer data |
| Operator-set cycle time is a first-class input; a fixed cycle is split by demand, not re-optimized | Matches the ANDAR field workflow ("they set a cycle, say 180 s, and the lanes split it"); Webster chooses the cycle when none is set |
| Edits = full ops list re-applied to untouched plain-XML base | AGENTS §8 reproducibility, trivially reviewable |
| Evaluation window = warm-up 5 min + capped 30 min slice at period-average rates | AGENTS §11 compute cap; keeps free-tier feasible |
| SQLite (stdlib) for projects/jobs/cache | AGENTS §3 storage choice; zero external DB |
| Leaflet + recharts on the frontend | Boring, free, matches the ANDAR Dashboard's stack/feel |
| Overpass for bbox import, OSM XML file upload always available | Both free; file upload is the reliable path if Overpass rate-limits |

---

## 4. Phases (from AGENTS §5) — goals and done-when

### Phase 1 — Headless core (backend + SUMO, no web anything)
**Goal:** from an OSM file and a demand CSV, produce queue, delay, and
throughput per approach, on the command line, reproducibly.

Done when:
- [ ] `scripts/check_env.py` proves SUMO and Python are usable (version recorded).
- [ ] A committed fixture intersection (generated OSM XML) builds via `netconvert`.
- [ ] All 8 vehicle types from AGENTS §6 defined in ONE config file, written to
      `vtypes.add.xml`; a permission check confirms every class can actually
      route (or a fallback remap is applied and documented).
- [ ] Approaches labeled (N/E/S/W), turns classified L/T/R, turn pairs listed.
- [ ] A short simulation runs clean: vehicles enter, move, exit; 0 teleports,
      0 collisions on the fixture.
- [ ] `scripts/run_headless.py` prints a metrics summary (delay, queue,
      throughput per approach) and writes `metrics.json`; evidence recorded.
- [ ] README.md exists with a quickstart; pytest is green.

### Phase 2 — Demand and optimization, headless
**Goal:** counts CSV → per-period optimization → human-readable plans, with
validation, all from the CLI.

Done when:
- [ ] Strict CSV validator with all error cases unit-tested (both schemas).
- [ ] Simple-format counts (time + total, optional approach) expand to full
      rows through the labeled assumption engine; every inferred dimension
      is reported and editable.
- [ ] An operator-fixed cycle time (e.g. 180 s) is honored exactly; the
      optimizer splits it across phases by demand and labels it
      `operator-set`.
- [ ] Periods (AM/midday/PM/night defaults) assigned; `no_data` periods are
      refused, not invented.
- [ ] Webster two-phase timing computed and unit-tested against a hand-worked
      example.
- [ ] Bounded candidate search evaluated across fixed seeds; score, mean and
      variance reported; SQLite run cache demonstrably prevents re-runs.
- [ ] GEH statistic implemented and reported per period.
- [ ] `scripts/optimize_headless.py` prints before/after per period plus plans;
      enforcer plan text matches the AGENTS §9 format for an unsignalized
      variant of the fixture.
- [ ] Objective weights (with their GUESS status) stored inside every result.

### Phase 3 — Backend API
Done when:
- [ ] Every endpoint in `docs/api.md` is live, with typed request/response
      models, the shared error envelope, and job lifecycle.
- [ ] TestClient tests cover happy paths AND each documented error code.
- [ ] A job can be created via curl on a fixture project and polled to `done`
      (transcript recorded). Concurrent job guard works (409).
- [ ] Overpass bbox import works for one real small area (transcript) or the
      file-upload path is used and documented.

### Phase 4 — Frontend
Done when:
- [ ] Project create (bbox draw or .osm.xml upload), network view, all five
      editor ops, CSV upload with error tables, simulate/optimize with live
      job progress, results with before/after + variance + GEH badge, plan
      view with print, all working against the API.
- [ ] Backend offline → banner + read-only demo mode (no blank screen).
- [ ] Every number labeled "simulated estimate" where required; assumed data
      labeled "assumed". Vitest green; API types mirror `docs/api.md`.

### Phase 5 — Deployment and hardening
Done when:
- [ ] One Docker image (FastAPI + SUMO) builds, boots, and serves the fixture
      pipeline inside the container (transcript).
- [ ] Compute caps enforced from config; workers ≤ CPU−1; cache on.
- [ ] 2–3 pre-computed demo projects committed under `data/demo/` (+ static
      copies for the frontend); demo mode verified with the backend stopped.
- [ ] README documents exact free deploy steps (Cloudflare Pages; Oracle
      Always Free VM or Cloudflare Tunnel) verified from a clean machine.
- [ ] 2–3 real intersections tested with real counts; assumptions reviewed.

---

## 5. Top risks and mitigations

| # | Risk | Mitigation |
|---|---|---|
| 1 | **SUMO setup/version drift** (not on PATH on Windows; Docker distro ships a different SUMO version) | All binaries resolved through one module (`app/sim/binaries.py`); exact versions recorded in `docs/assumptions.md` and in the container verification; Docker base image pinned |
| 2 | **OSM import quality at real intersections** (dual carriageways, missing tags, weird geometry) | `junctions.join` + editor limited to the 5 AGENTS §8 ops; `netconvert` validation after every apply with plain-language errors; a human who knows the real intersection reviews before optimizing (AGENTS §15) |
| 3 | **vClass permissions silently break routing** (moped/custom classes banned by OSM-derived edge permissions) | Dedicated permission-check task (1.9) after import; automatic fallback remap (tricycle/ebike → passenger) that is *reported*, not silent; assumption documented |
| 4 | **Free-hosting limits / optimizer runtime** | Warm-up + capped 30-min evaluation slice; candidate and seed caps in config; workers = min(CPU−1, cap); SQLite result cache; Oracle Always Free VM (4 OCPU) targeted, never tiny sleeping tiers; precomputed demo mode means the site never depends on a live backend |
| 5 | **Overpass rate limits / network dependency** | OSM file upload is always a first-class path; Overpass calls are area-guarded (tiny bbox only) with retry/backoff; raw OSM cached per project |
| 6 | **Demand data gaps or implausible counts** | `no_data` periods refuse to optimize (stop and ask); simple-format totals expand via the labeled, editable assumption engine (turn/class/approach splits); partial movement gaps become labeled `assumed_zero`; GEH at the data's granularity gates trust in the UI |
| 7 | **Gridlock / teleports hiding as "results"** | Every run counts teleports/collisions; sanity checks in CLI + tests assert 0 on the fixture; results carry the warning counts |
| 8 | **Weak-model execution mistakes** (this plan is executed by a cheaper model) | Tiny ordered tasks, exact files, exact commands, exact expected output, explicit do-NOT-touch lists, mandatory verify evidence, stop-and-ask rule (§1) |

---

## 6. Repo layout after all phases (delta from AGENTS §4)

`AGENTS.md` §4 is the structure. Additions this plan makes (all inside it):
`backend/app/{sim,demand,optimize,plans,api,models}/` modules as listed in the
phase files; `backend/tests/` (+ committed `fixtures/` — generated OSM and CSV,
small); `scripts/{check_env,run_headless,optimize_headless,make_demo}.py`;
`docs/{PLAN.md,api.md,assumptions.md,OPEN_QUESTIONS.md,tasks/}`; Dockerfile;
`data/` gitignored except `data/demo/`; frontend per AGENTS §4 with
`frontend/public/demo/` static copies.

Nothing in this plan adds a paid service, a city-wide mode, PH-quirk modeling,
day-of-week logic, or reinforcement learning.
