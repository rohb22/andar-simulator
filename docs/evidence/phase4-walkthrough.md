# Phase 4 walkthrough — create → edit → upload → optimize → plans

Manual record for Task 4.9 (Phase 4, React frontend). Everything below was
done against a real backend, a real SUMO install and the committed fixture,
on 2026-12-07. Screenshots live next to this file (`docs/evidence/*.png`) and
are named at each step.

Environment at the time of the walkthrough:

| Item | Value |
|---|---|
| OS / shell | Windows, PowerShell 5.1 |
| Node | v24.16.0 (`frontend/`) |
| Python | 3.14.8 (`.venv/`) |
| SUMO | Eclipse SUMO 1.26.0, `SUMO_HOME` set |
| Backend | `http://127.0.0.1:8020` (port 8020 chosen to avoid the example's 8000) |
| Frontend | Vite dev server (`npm run dev`) |

---

## 1. Running the stack

### Backend (port 8020, detached)

```powershell
Start-Process -FilePath ".venv\Scripts\python.exe" `
  -ArgumentList "-m","uvicorn","app.main:app","--app-dir","backend","--port","8020" `
  -WorkingDirectory (Get-Location) -WindowStyle Hidden

Invoke-RestMethod http://127.0.0.1:8020/health | ConvertTo-Json
# -> status / sumo_version 1.26.0 / cpu_workers ...
```

`--app-dir backend` puts `app/` on the import path while the working directory
stays the repo root, so `data/` (SQLite + project folders) resolves exactly as
in the CLI runs.

### Frontend

`frontend/.env` (gitignored) holds the base URL:

```
VITE_API_URL=http://127.0.0.1:8020
```

Then:

```powershell
cd frontend
npm run dev
# Vite prints http://localhost:5173
```

**No-BOM gotcha.** On this machine `/new` first rendered
`VITE_API_URL is not set — copy frontend/.env.example to frontend/.env …` on
every page, although the file existed. The cause: `.env` had been created with
`Set-Content`/`Out-File`/`>`, which on Windows PowerShell writes UTF-16 (and
PowerShell 7 writes UTF-8 **with** a BOM). Vite's dotenv parser then sees the
first key as `\uFEFFVITE_API_URL`, so `import.meta.env.VITE_API_URL` is
`undefined`. Writing the file BOM-free fixed it — and Vite must be restarted
afterwards, `.env` is read at server start:

```powershell
[IO.File]::WriteAllText(
  (Join-Path (Get-Location) "frontend\.env"),
  "VITE_API_URL=http://127.0.0.1:8020`r`n",
  (New-Object System.Text.UTF8Encoding($false))
)
```

The same trap applies to any hand-created `frontend/.env`; `frontend/.env.example`
is ASCII and committable, `.env` is not.

---

## 2. Click path

Order walked: **create (draw) → create (file) → project → network → editor →
demand → run/optimize → results → plans → offline → retry**.

### 2.1 Create from a drawn bbox — `phase4-create.png`

- `/new` → name "Muntinlupa visual QA crossing", source **Draw area on map**,
  map centred on Muntinlupa (14.4093, 121.0475).
- First two-click draw used the default viewport corners → **56 km²**. The
  client-side guard refused it: the submit row showed
  *"Shrink the selection to 0.5 km² or less."* and **Create project** stayed
  disabled (the backend's `AREA_TOO_LARGE` is never reached for a client-drawn
  box). That oversized state was not captured as a separate PNG; the committed
  screenshot is the state right after the valid redraw.
- Second draw: a ~0.216 km² box around the junction. The same submit row now
  reads **Selected area: 0.216 km²** and **Create project** is enabled. This is
  the committed screenshot.
- Create → `POST /projects` (JSON bbox) → navigated to `/p/<id>` with the
  junction candidates from the 201 body.

### 2.2 Create from an OSM file (the path the QA actually kept)

Because Overpass is unreachable from this network (section 3.1), the project
used for the rest of the walkthrough was created from an OSM file:

- `/new` → source **Upload OSM file** → `backend\tests\fixtures\crossing.osm.xml`
  → name "Visual QA crossing (file path)" → Create.
- The result is the project `p_e66002da` — file upload, `network_ready`, one
  target junction (junction 1, four incoming edges, `priority`), visible in the
  header of every later screenshot.

### 2.3 Project page — `phase4-project.png`

The `/p/p_e66002da` landing state at the 4.2 commit: project header (status,
id, `file upload`, created time, target junction), the **Target junction** card
with the "use this junction" control, and the four tabs (Network / Demand /
Run & results / Plans). This PNG predates 4.3–4.4, so the Network tab body
still reads "Placeholder — arrives in tasks 4.3–4.4"; the same page after 4.3
is the next screenshot.

### 2.4 Network view — `phase4-network.png`

- Network tab on `p_e66002da`: **network v1**, `8 edges · 5 junctions ·
  target junction 1`.
- Junction dots, edge polylines coloured by lane count (legend 1/2/3+ lanes),
  the target junction highlighted in orange, and the N/E/S/W approach labels at
  the arm midpoints. Tooltips carry name / lanes / speed / one-way (not
  visible in a static PNG, verified by hover).

### 2.5 Editor — `phase4-editor.png`

- Clicked edge `-201` (N arm, two-way, 2 lanes).
- Staged **lane count 2** → the ops list shows `edge -201 → 2 lanes`,
  **1 staged op**, `Apply 1 op` enabled.
- Applied. The backend rebuilt from the untouched OSM base and returned
  `network_version` **v2**; the map re-rendered and the Network tab showed v2.
  The stored state of that apply is
  `data/projects/p_e66002da/net/network_state.json`:

  ```json
  {
    "network_version": 2,
    "ops": [{ "op": "set_lane_count", "edge_id": "-201", "count": 2 }]
  }
  ```

  The committed editor PNG was taken with the op staged (pre-Apply); the
  applied v2 is the state every later step ran on.
- The committed PNG records the lane-count op (the one that produced v2). The
  panel also offers the other four ops — speed, one-way toggle, turn ban
  (ctrl-click two edges), junction type — and `Restore OSM base` (`ops: []`);
  those controls are covered by the 4.4 unit tests rather than a separate
  screenshot, so this record does not claim an individual capture of each.

### 2.6 Demand upload — `phase4-demand.png`

- Demand tab → uploaded `backend\tests\fixtures\demand_simple.csv`
  (intersection totals per bin: 300+300 AM, 180+180 midday, 360+360 PM, 60
  night).
- `POST /demand` returned `format: simple_intersection`: format badge
  **simple totals**, all four periods `complete` (AM Peak 600 veh, Midday 360,
  PM Peak 720, Night 60).
- **Assumptions applied** panel listed all three inferred dimensions, each
  prefixed **ASSUMED**: `approach_split` (not editable), `turn_split` (editable,
  values T=0.7 · R=0.15 · L=0.15 at first), `class_all_car` (not editable).
- Edited the turn split to **T=80 / R=10 / L=10** and pressed
  *Re-upload with these assumptions*. The same file was re-sent with
  `turn_split={"T":0.8,"R":0.1,"L":0.1}`; the stored
  `demand/upload_meta.json` now holds exactly that split, and the panel shows
  the new values. The committed screenshot is that re-uploaded state
  ("same file: demand_simple.csv").
- A broken CSV is rejected with every `CsvError` (row + code + message) in a
  table and the stored demand is left untouched; that path is exercised by the
  demand tests. The committed screenshot is the successful re-upload state.

### 2.7 Run & optimize, live progress — `phase4-results.png`

- Run & results tab: period **AM Peak** selected (the other three are listed
  with their chips and vehicle totals; a `no_data` period would be disabled
  with its reason).
- Operator cycle typed **180** in the "operator-set cycle — the tool splits it,
  never changes it" field, then **Optimize** → `POST /optimize`
  (`periods: ["am_peak"]`, `period_cycles: {"am_peak": 180}`) → job
  `j_462efdf1`.
- The page polled `GET /jobs/{id}` every 2 s and showed the progress bar with
  the job's `step` text; it moved `queued → running (step text changes) → done`
  and stopped at done (the state machine now lives in `lib/jobPoll.ts` and is
  fake-timer tested).
- Finished in **5.6 s wall time**, 5 candidates evaluated, 3 cached runs. The
  result screen keeps the persistent banner **"Simulated estimates — validate
  in the field."** above the before/after bars.
- The fixture is an honest negative result: on this one-junction toy network
  the optimizer's best candidate is *worse* than the as-is before scenario
  (avg delay 6.45 s → 26.75 s), so the stored period carries the warning
  *"no candidate improved on the before scenario — inspect demand, caps, and
  the network"*. Nothing was massaged to look better (AGENTS §2.4). The PNG
  captures the top of the result page; the exact numbers below come from the
  stored payload, which the page renders unchanged:

  ```
  before: avg_delay_s 6.447, avg_queue_veh 0.0021, throughput_vph 296
  after:  avg_delay_s 26.752, avg_queue_veh 0.3284, throughput_vph 296
  validation: matches, level "intersection", 100% of pairs under GEH 5
  ```

- GEH is shown **with its level**: green chip `matches — intersection level`,
  detail "100% of pairs below GEH 5", plus the pair table.

### 2.8 Plans — `phase4-plans.png`

- Plans tab → one card per period. AM Peak card:
  - `ENFORCER` kind badge (the junction is `priority`, so the plan is
    hand-held enforcement, not signal timing), `window 07:00-09:00`, cycle
    source chip **OPERATOR-SET**;
  - the plan text in a `<pre>` block: two phases held 86 s each, cycle
    180 s (operator-set — split by demand) + 4 s clearance per change,
    `Expected: avg delay 6s -> 27s (simulated)`, demand basis with the three
    assumed dimensions, GEH line and objective/weights.
- **Byte-exact**: the card renders `plan.text` as received; the block in the
  PNG was compared line by line against the `text` field in
  `data/projects/p_e66002da/results/j_462efdf1.json` and is identical. The
  frontend never rewrites enforcer instructions (Task 4.7).
- **Print / Save as PDF** uses the `@media print` stylesheet in
  `frontend/src/print.css` (nav, tabs and banner hidden), so a browser print
  gives a clean plan sheet without a PDF library. The committed PNG shows the
  screen view, not the print preview.

### 2.9 Backend offline — `phase4-offline.png`

- Stopped the uvicorn process, reloaded the app. After the 3 s `/health`
  deadline the global banner appeared:
  **"Backend offline — demo mode (read-only)"** with the backend URL, the
  failure reason (`Failed to fetch`) and **Retry connection**.
- Navigating to the live project URL `/p/p_e66002da` showed the
  read-only page instead of an error blank: "To open a live project you need
  the backend at http://127.0.0.1:8020. It is unreachable right now…".
- `/` in demo mode would list `/demo/index.json`; no demo set is bundled yet
  (Phase 5 generates it), so that page honestly says **"no demo projects
  bundled yet"** and links back — no invented project, no blank screen. The
  4.8 QA run also checked the console for uncaught errors from the dead
  backend and found none.
- Restarted the backend and pressed **Retry connection**: banner disappeared,
  the live project list returned, `p_e66002da` opened normally again.

---

## 3. Environment findings and known warts

### 3.1 Overpass is unreachable from this network

`POST /projects` with a bbox failed with the API's `OVERPASS_FAILED` envelope;
a direct request to the Overpass endpoint from this machine returned **HTTP
000** (connection never established — no DNS/TLS answer, not a timeout at the
API layer). Consequences recorded here:

- the **file-upload path is the working route** on this network, and it is the
  one this walkthrough used (`crossing.osm.xml`);
- the bbox create flow itself was still exercised up to the client guard and a
  valid 0.216 km² selection (2.1), but its backend import could not complete
  here. Re-test the Overpass path from a network that can reach it before
  relying on it.

Nothing was stubbed: no fake network was returned for the failed import.

### 3.2 Speed input flags the raw-float prefill as invalid (cosmetic)

The editor prefills the speed field from the network's `speed_kmh`
(e.g. `50.004000000000005`, straight from `netconvert`) and gives the input
`step={1}`. The browser's native constraint validation therefore marks the
form invalid: pressing **Stage speed** without editing is blocked by the
browser, and the long float is ugly. Editing the value to a whole number works
(and that is how the speed op was exercised). **Phase 5 polish candidate:**
round the prefill for display (`Math.round` / one decimal) and/or relax the
step — the backend already owns the real 5..100 limit.

### 3.3 Candidates table is absent from the inline optimize payload (cosmetic)

`ResultsView` renders the top-10 candidate table from
`period.candidates_top10`. The stored *inline* `result.periods[]` is the
8-field `PlanOutput` summary and does not carry that key — the top-10 list
lives in the **raw** period dict of the stored result file
(`results/j_462efdf1.json`, `raw[].candidates_top10`, 5 entries for this run).
So the UI correctly says "this stored result carries no `candidates_top10`
table" instead of fabricating one, but the data the user wants is one file
away. **Phase 5 polish candidate:** include `candidates_top10` in the inline
period payload (contract change — needs `docs/api.md` first, AGENTS §2.7) or
add a small endpoint that serves the raw period.

Both warts are presentation/wiring only; neither affects a simulated number.

---

## 4. Status at close

- Frontend: `npx vitest run` → **9 files, 102 tests passed** (envelope parsing,
  job polling state machine, GEH badge, period chips, ops list, plus the
  page/display helpers).
- Frontend build: `npm run build` → `tsc -b` clean, Vite build clean
  (only the existing >500 kB chunk-size advisory).
- Backend: `.venv\Scripts\python.exe -m pytest backend\tests -q` →
  **202 passed** (one pre-existing Starlette deprecation warning).
