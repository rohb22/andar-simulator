# Phase 4 — Frontend (React + TypeScript + Vite)

> Prerequisite: **Phase 3 green** (the UI must never wrap an unverified
> simulation — AGENTS §2.1). Execution rules: see the top of
> `docs/tasks/phase-1.md`.
> Style reference: the ANDAR `Dashboard` project (Desktop) — React + Vite,
  recharts, honest "simulated" labeling. Keep it that plain.
> Stack decisions (boring, free): Vite + React + TypeScript, `react-leaflet`
  + Leaflet (OSM raster tiles), `recharts`, `react-router`. No UI framework.
  All commands from `frontend/`.
> The typed API client mirrors `docs/api.md` schemas EXACTLY — if the
  contract and the code disagree, the contract wins; ask before changing it.

---

### Task 4.1 — Scaffold + typed client + env

- **Files:** `frontend/` (Vite scaffold), `frontend/src/api/client.ts`,
  `frontend/src/api/types.ts`, `frontend/.env.example`
  (`VITE_API_URL=http://127.0.0.1:8000`), `frontend/src/api/demo.ts`.
- **Steps:** `npm create vite@latest . -- --template react-ts`; install
  `react-leaflet leaflet react-router-dom recharts`; write `types.ts` by hand
  from `docs/api.md` (Project, Job, Metrics, GehReport, TimingPlan,
  PlanOutput, DemandSummary, NetworkGeometry, EditOp, error envelope);
  `client.ts` wraps fetch with the env base URL, typed calls per endpoint,
  one `ApiError` class carrying the envelope; `demo.ts` loads
  `/demo/index.json` statics with the same types.
- **Verify:** `npm run build` succeeds; `npx vitest run` (one smoke test
  asserting `ApiError` parsing of a canned envelope).
- **Expected:** build clean, `1 passed`.
- **Do NOT touch:** backend.

### Task 4.2 — Router, project list, create (bbox draw or file)

- **Files:** `frontend/src/pages/{ProjectList,ProjectCreate}.tsx`,
  `frontend/src/components/MapPicker.tsx`.
- **Steps:** routes `/` (list), `/new` (create), `/p/:id` (project tabs:
  network / demand / run / plans); create page: Leaflet map centered on
  Muntinlupa (14.4093, 121.0475), **two-click bbox** selection (click corner
  A then corner B → drawn rectangle, area guard client-side ≤ 0.5 km² with a
  friendly warning) OR a file input for `.osm.xml`; submit → `POST /projects`
  (JSON bbox or multipart) → navigate to the project; junction candidates
  listed with a "use this junction" control (`POST /projects/{id}/junction`).
- **Verify:** `npm run dev`, create a project from the fixture file and from
  a drawn bbox (backend running); screenshot both into
  `docs/evidence/phase4-create.png`.
- **Expected:** project appears in list with status `network_ready`.
- **Do NOT touch:** backend, api.md.

### Task 4.3 — Network viewer

- **Files:** `frontend/src/pages/NetworkPage.tsx`,
  `frontend/src/components/NetworkMap.tsx`.
- **Steps:** fetch `GET /network`, draw junction dots + edge polylines from
  `shape`, color lanes by `lane_count`, tooltip = name/lanes/speed/one-way;
  approach labels (N/E/S/W) rendered at edge midpoints; selected junction
  highlighted; `network_version` shown.
- **Verify:** with the fixture project, the four arms + labels render;
  screenshot `docs/evidence/phase4-network.png`.
- **Expected:** 4 labeled arms visible; page works after an edit re-fetch.
- **Do NOT touch:** editor logic (next task).

### Task 4.4 — Editor (the 5 ops, nothing more)

- **Files:** `frontend/src/components/Editor.tsx` (+ small forms).
- **Steps:** click an edge → panel with lane count / speed / one-way toggles;
  click junction → type selector (traffic_light / priority / unregulated);
  ctrl-click two edges → turn permission toggle; every change updates a local
  **ops list** panel (visible, removable); `Apply` sends the FULL list
  (`POST /network/edits`); `valid: false` → red error list, net unchanged;
  `ops: []` reset button ("restore OSM base"). No other editing capability —
  resist scope creep (AGENTS §8/§14).
- **Verify:** set lane count 2 on one fixture arm; set speed 40; toggle
  one-way; ban one turn; set junction to priority — each applies, version
  bumps, map re-renders; screenshot `docs/evidence/phase4-editor.png`.
- **Expected:** 5 ops each proven; a bogus op shows plain errors.
- **Do NOT touch:** backend.

### Task 4.5 — Demand upload page

- **Files:** `frontend/src/pages/DemandPage.tsx`,
  `frontend/src/api/templates.ts`.
- **Steps:** two template CSV download links (full + simple, header and one
  example row each); file input → `POST /demand`; on `400 VALIDATION`
  render every `CsvError` (row + code + message) in a table; on success show
  `DemandSummary`:
  - a format badge (`full` / `simple per-approach` / `simple totals`);
  - per-period status chips (`complete` green / `no_data` amber with
    "provide data — the optimizer will not invent it");
  - an **Assumptions applied** panel rendering every `demand.assumptions`
    entry with its `detail` and `values`, each prefixed **"assumed"**; for
    `editable: true` entries (turn split, PH mix, counts-unit) show inline
    controls (percent inputs / toggles) that resubmit the upload with
    `turn_split` / `assume_ph_mix` / `counts_unit`; render `demand.notes`
    (e.g. resolved header aliases) as informational lines;
  - `assumed_zero` rows labeled **"assumed"** (AGENTS §7);
  - the approach-mapping review step (if a 400 lists valid labels, show a
    mapping form that resubmits with `approach_map`).
- **Verify:** upload `counts_full.csv` (4 periods), then
  `demand_simple_approach.csv` (assumptions panel visible with editable turn
  split), then a broken CSV; screenshot the three states
  `docs/evidence/phase4-demand.png`.
- **Expected:** errors verbatim from the API; every inferred dimension
  visible with an "assumed" label; GEH level is displayed in Results (4.6).
- **Do NOT touch:** csv parser (backend).

### Task 4.6 — Run & results pages

- **Files:** `frontend/src/pages/RunPage.tsx`,
  `frontend/src/components/ResultsView.tsx`.
- **Steps:** period selector (only `complete` periods selectable; `no_data`
  shown disabled with reason) → optional **cycle time input** per period
  (blank = Webster chooses; e.g. "180" = operator-fixed cycle, sent as
  `cycle_s`/`period_cycles`) → `POST /simulate` then `POST /optimize`;
  poll `GET /jobs/{id}` every 2 s → progress bar with `step` text; on done
  render: before/after grouped bars (avg delay s, avg queue veh, throughput
  vph) **with seed variance as error bars**, per-approach delay table, GEH
  badge **with its level** (`matches` green / `does_not_match` red /
  `no_data` grey) and pair table, candidate table (top 10), plan cycle
  line showing `operator-set — split by demand` when `cycle_source` is
  `"operator"`, and the persistent banner "simulated estimates —
  validate in the field" (AGENTS §9/§10).
- **Verify:** run optimize for AM peak on the fixture; screenshot
  `docs/evidence/phase4-results.png`.
- **Expected:** progress transitions visible; before/after numbers match the
  API JSON exactly (no client-side recomputation of metrics).
- **Do NOT touch:** optimizer.

### Task 4.7 — Plan view + printable export

- **Files:** `frontend/src/pages/PlansPage.tsx`, `frontend/src/print.css`.
- **Steps:** `GET /plans` → one card per period: `kind` badge
  (signalized/enforcer), the plan text rendered as preformatted text (exactly
  what the backend produced — the frontend does NOT reword enforcer
  instructions), the `Expected: … (simulated)` line, GEH line, weights line;
  browser print stylesheet (`@media print`) hiding nav → "Print / Save as PDF"
  button (satisfies the AGENTS §9 printable requirement; no PDF library).
- **Verify:** print preview shows a clean one-page plan; screenshot
  `docs/evidence/phase4-plans.png`.
- **Expected:** plan text identical to backend `text` field.
- **Do NOT touch:** plan generator.

### Task 4.8 — Demo fallback (backend offline)

- **Files:** `frontend/src/api/demo.ts` (finish), hook in `App.tsx`.
- **Steps:** on app load call `/health` with a 3 s timeout; failure → global
  banner "Backend offline — demo mode (read-only)" + all data comes from
  `demo.ts` statics; create/run buttons disabled with a tooltip; a "retry
  connection" button re-checks health. Never a blank screen (AGENTS §11).
- **Verify:** stop the backend, reload → banner + demo project browsable
  (network/demand/results/plans pages, read-only); screenshot
  `docs/evidence/phase4-demo.png`; start backend, hit retry → live again.
- **Expected:** zero console errors from the dead backend (handled, not
  thrown).
- **Do NOT touch:** demo JSON content (Phase 5 generates it).

### Task 4.9 — Vitest pass

- **Steps:** unit tests: envelope parsing, job polling state machine (fake
  timers), GEH badge thresholds, period chips logic, ops-list add/remove
  purity. Keep the suite fast and DOM-light (`@testing-library/react` only
  where needed).
- **Verify:** `npx vitest run` and `npm run build` both clean; full manual
  walkthrough create→edit→upload→optimize→plans recorded in
  `docs/evidence/phase4-walkthrough.md` (commands + screenshots).
- **Expected:** `0 failed`.
- **Do NOT touch:** backend.

---

## Phase 4 is done when

- A human can: draw a bbox (or upload OSM), pick the junction, make all five
  edit types, upload counts and see exact errors, run simulate/optimize with
  live progress, read before/after + variance + GEH, and print a plan.
- Backend-offline shows the banner and read-only demo — never a blank screen.
- Every simulated number on screen carries its "simulated estimate" /
  "assumed" labeling; metrics are never recomputed client-side.
- Vitest + build are green; types match `docs/api.md`.
