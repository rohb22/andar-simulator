# Phase 3 — Backend API (FastAPI)

> Prerequisite: **Phases 1–2 fully green.** Execution rules: see the top of
> `docs/tasks/phase-1.md`. Extra rule for this phase: `docs/api.md` is the
> contract — implement it exactly, and if you must deviate, STOP and ask the
> human first (AGENTS §12: update the contract *before* changing endpoints).
> Every response below uses the schemas and error envelope already defined in
> `docs/api.md`.

---

### Task 3.1 — App skeleton, error envelope, /health

- **Goal:** a running FastAPI app with the shared exception handlers.
- **Files:** `backend/app/main.py`, `backend/app/models/errors.py`,
  `backend/app/api/__init__.py`, `backend/tests/test_api_health.py`.
- **Steps:** create the app; CORS from env `API_CORS_ORIGIN` (default `*`,
  no cookies anywhere); exception handlers that render the exact
  `{ "error": { code, message, details } }` envelope for HTTPException and
  unhandled errors; mount routers under no prefix (paths are exactly as in
  `docs/api.md`); `/health` returns status + `sumo_version()` +
  `cpu_workers = max(1, min(os.cpu_count() - 1, cfg.MAX_WORKERS))` (add
  `MAX_WORKERS = 4` to config with the AGENTS §11 comment).
- **Verify:** `.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir
  backend` then in another shell `curl http://127.0.0.1:8000/health` (and a
  TestClient test asserting the shape). Stop the server after.
- **Expected:** 200 with `sumo_version` matching Phase 1's recorded version.
- **Do NOT touch:** Phase-1/2 modules' internals (import them, don't edit).

### Task 3.2 — SQLite stores (projects, jobs)

- **Files:** `backend/app/db.py`, `backend/tests/test_db.py`.
- **Steps:** stdlib `sqlite3` at `data/app.db` (WAL). Tables:
  `projects(id TEXT PK, name, source, junction_id, status, created_at)`,
  `jobs(id TEXT PK, kind, project_id, status, progress, step, error_json,
  result_path, created_at, updated_at)`. Thin helper functions only — no ORM.
  Ids: `p_<8hex>` / `j_<8hex>` (`uuid.uuid4().hex[:8]`).
- **Verify:** pytest roundtrip tests (insert/update/list).
- **Expected:** `3+ passed`.
- **Do NOT touch:** api routers beyond wiring calls.

### Task 3.3 — Project create/list/detail + junction select + OSM fetch

- **Files:** `backend/app/api/projects.py`, `backend/app/sim/osm_fetch.py`,
  `backend/tests/test_api_projects.py`.
- **Steps:**
  - `osm_fetch.py`: `fetch_bbox_osm(bbox) -> str` using **stdlib
    `urllib.request`** (no new dependency) against `https://overpass-api.de/api/interpreter`
    with the query `[out:xml][timeout:90];(way["highway"]({{bbox}}););(._;>;);out meta;`
    (substitute `min_lat,min_lon,max_lat,max_lon`). Guards: bbox area ≤
    0.5 km² → else `AREA_TOO_LARGE`; 2 retries with 5 s/15 s backoff → else
    `OVERPASS_FAILED` telling the user to upload an .osm.xml file instead.
  - `POST /projects`: JSON `{name, bbox}` or multipart `{name, osm_file}`;
    save raw `osm/raw.osm.xml`; `build_from_osm` into `net/` (plain files
    included); auto-select the junction with the most incoming edges; return
    project + `junction_candidates` (top 5) per the contract.
  - `POST /projects/{id}/junction`, `GET /projects`, `GET /projects/{id}` per
    contract; 404s use the envelope.
  - Tests: create from the fixture `.osm.xml` (multipart, tmp project dir —
    make the projects root overridable via env `ANDAR_DATA_DIR` so tests never
    touch real `data/`); duplicate-name allowed; unknown id → 404 envelope.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_api_projects.py -q`
- **Expected:** `4+ passed`. (A live Overpass call is NOT tested — it is
  verified manually once in Phase 5 or when the human provides a real bbox.)
- **Do NOT touch:** `build_net.py`.

### Task 3.4 — Network geometry endpoint

- **Files:** `backend/app/api/network.py`, `backend/tests/test_api_network.py`.
- **Steps:** `GET /projects/{id}/network` — sumolib read; junctions with
  lon/lat (use the net's projection: `net.convertXY2LonLat(x, y)`); edges with
  shape as lon/lat arrays, `lane_count`, `speed_kmh` (`edge.getSpeed()*3.6`),
  `one_way` (`not edge.getToNode().getIncoming()`-style check — verify with
  sumolib API during implementation), lane permissions, compass `label` for
  target-junction edges only; `turns` from Phase-1 `turn_pairs`;
  `network_version` = a counter stored on the project row (starts 1).
- **Verify:** pytest: fixture project returns 4 labeled approach edges, 12
  turns, shapes parse as floats.
- **Expected:** `2 passed`.
- **Do NOT touch:** the frontend (Phase 4).

### Task 3.5 — Edit ops + edits endpoints

- **Files:** `backend/app/sim/netedit.py`, `backend/app/api/edits.py`,
  `backend/tests/test_api_edits.py`.
- **Steps:**
  - `netedit.py` — the five plain-XML patchers operating on a **copy** of the
    base plain files (never in place): `set_lane_count(edge_id, n)` (rewrite
    `numLanes` in `.edg.xml`), `set_speed(edge_id, kmh)` (`speed` in m/s),
    `toggle_one_way(edge_id)` (flip and mirror `numLanes`/direction per
    netconvert plain-XML semantics — implement as: read the edge, if it has a
    reverse twin edge flip which one carries lanes, else error `EDIT_FAILED`
    with a plain-language message), `set_turn_permission(from, to, allowed)`
    (add/remove a `<connection>` in `.con.xml`), `set_junction_type(jid,
    jtype)` (reuse Phase-2 `tls.set_junction_type` logic — call it, don't
    copy). After all ops: `rebuild_from_plain` → that IS the validation; on
    `SumoError` return each netconvert error line in `details`.
  - `POST /projects/{id}/network/edits` takes the **full ops list** (contract
    semantics), stores it as `net/edits.json` only when the rebuild succeeds,
    bumps `network_version`, writes the new `net.net.xml`. On failure the old
    net stays and the errors come back with `valid: false`.
  - `GET /projects/{id}/network/edits` returns the stored list.
  - All messages plain-language (e.g. "edge 'E2' does not exist in this
    network — refresh the map view").
  - Tests: apply each of the 5 ops to the fixture project one at a time
    (each returns `valid: true`, version bumps); an op on a fake edge id →
    `valid: false` + envelope; `ops: []` resets to base (version bumps).
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_api_edits.py -q`
- **Expected:** `6+ passed`.
- **Do NOT touch:** `tls.py` (reuse it).

### Task 3.6 — Demand endpoints

- **Files:** `backend/app/api/demand.py`, `backend/tests/test_api_demand.py`.
- **Steps:** `POST /projects/{id}/demand` (multipart `csv_file`, optional
  `approach_map` JSON field, optional `turn_split` JSON field, optional
  `assume_ph_mix` form field) — run the strict parser (both schemas,
  `docs/api.md`); on errors return `400 VALIDATION` with every `CsvError`;
  on success `save_counts`, then `expand_counts` (with the project's
  approach labels from the net; forward `turn_split`/`assume_ph_mix`),
  `period_summary`, and a dry-run `build_period_flows` label check
  (approach labels resolvable after mapping — if not, `400 VALIDATION`
  listing valid labels). The response's `demand.format` and
  `demand.assumptions` come from the parse + expansion. Set project status
  `demand_ready`. `GET /projects/{id}/demand` returns the stored summary +
  `approach_map`.
- **Verify:** pytest: upload `counts_full.csv` → 200 with 4 `complete`
  periods, `format: "full"`, `assumptions: []`; upload
  `demand_simple_approach.csv` → 200 with `format: "simple_approach"` and a
  non-empty `assumptions` list (turn split + class entries); upload
  `demand_simple.csv` → 200 including the `approach_split` assumption;
  upload a broken CSV (Phase-2 test cases) → 400 with the codes; upload
  with `approach_map {"NE":"N"}` after renaming labels in a scratch CSV →
  200.
- **Expected:** `6+ passed`.
- **Do NOT touch:** `csv_parse.py`, `expand.py`.

### Task 3.7 — Jobs: simulate + optimize + polling

- **Files:** `backend/app/api/jobs.py`, `backend/app/jobs/runner.py` (new
  subpackage), `backend/tests/test_api_jobs.py`.
- **Steps:**
  - `runner.py`: module-level `ThreadPoolExecutor(max_workers=cpu_workers)`
    created at app startup; `submit_job(kind, project_id, fn)` inserts a
    `queued` row, then a wrapper thread flips it to `running`, calls `fn`
    (which writes progress via `update_job`), then `done` (with result JSON
    persisted under `data/projects/<id>/results/<job_id>.json`) or `failed`
    (with the envelope). One active job per project → `409 JOB_RUNNING`.
    On app startup, any `running` rows become `failed "interrupted"`.
  - `POST /simulate`: body `{period_id, scenario?}`; preconditions → `409
    PRECONDITION` (network + demand ready); job result = metrics + GEH per
    contract; progress across seeds.
  - `POST /optimize`: body `{periods?, seeds?, cycle_s?, period_cycles?}`
    (seeds ≤ 5; `cycle_s`/`period_cycles` implement the operator-fixed
    cycle workflow and are passed through to the optimizer); runs
    `optimize_period` per requested complete period, skipping `no_data`
    ones into `skipped_periods`; progress = evaluated candidates / total;
    result = contract payload; then attaches plan text via Phase-2
    `plans_payload`.
  - `GET /jobs/{id}`: the Job row, envelope 404 if unknown.
- **Verify:** pytest with a **stubbed** runner fn (fast; real SUMO runs are
  exercised by the CLI evidence from Phase 2): submit → poll → done; second
  submit → 409; unknown job → 404; failed fn → `failed` + envelope.
  Then one manual live check:
  `.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend`,
  upload the fixture project + `counts_full.csv` via curl, `POST /optimize`,
  poll `GET /jobs/{id}` until done, and **save the transcript** to
  `docs/evidence/phase3-transcript.txt` (curl commands + JSON responses).
- **Expected:** `5+ passed` tests + a transcript showing `queued → running
  (progress 37, step "evaluating candidate 15/41") → done` with a plan.
- **Do NOT touch:** `optimizer.py` internals (call it).

### Task 3.8 — Results + plans endpoints

- **Files:** `backend/app/api/results.py`, `backend/tests/test_api_results.py`.
- **Steps:** `GET /projects/{id}/results` (list summaries),
  `GET /projects/{id}/results/{result_id}`, `GET /projects/{id}/plans` (latest
  per period + the contract's `note`), 404s via envelope.
- **Verify:** pytest after running the stubbed optimize from 3.7; unknown ids
  → 404.
- **Expected:** `3 passed`.

### Task 3.9 — Full API pass + contract drift check

- **Goal:** everything green and nothing undocumented.
- **Steps:** run the whole suite; then read `docs/api.md` top to bottom and
  check every endpoint/method/error code is implemented and every implemented
  route is documented. Fix drift ONLY by asking the human first if it changes
  the contract (AGENTS §12).
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests -q`
- **Expected:** `0 failed`, no undocumented routes (paste the route list from
  a `/openapi.json` check into the commit message).
- **Do NOT touch:** frontend, Docker, deploy.

---

## Phase 3 is done when

- All `docs/api.md` endpoints live, typed (Pydantic), and tested, including
  every error code in the envelope table.
- A queued→done optimize job transcript exists for a real fixture project.
- The 409 guards (precondition + one-job-per-project) work.
- No endpoint deviates from `docs/api.md`; deviations that were unavoidable
  went through the human and the contract was updated first.
