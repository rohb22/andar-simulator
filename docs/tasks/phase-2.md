# Phase 2 — Demand and optimization, headless

> Prerequisite: **Phase 1 fully green** (all its Verify commands passed and
> were recorded). Read the execution rules at the top of
> `docs/tasks/phase-1.md` — they apply identically here.
> Extra rule: import from Phase-1 modules; never re-implement something that
> already exists (`flows.py`, `network.py`, `metrics.py`, `run.py`).

---

### Task 2.1 — Strict counts-CSV parser and validator

- **Goal:** validate exactly the AGENTS §7 rules; collect ALL row errors, not
  just the first.
- **Files:** `backend/app/demand/csv_parse.py`, `backend/tests/test_csv_parse.py`.
- **Steps:**
  1. `EXPECTED_COLUMNS = ["intersection_id", "approach", "turn", "time_start",
     "time_end", "vehicle_class", "count"]`.
  2. `class CsvError(code, row, message)`; `class CountsRow
     (intersection_id, approach, turn, time_start_s, time_end_s,
     vehicle_class, count)`; `class CountsResult(ok, errors, intersection_id,
     rows, classes_present)`.
  3. `def parse_counts_csv(text: str) -> CountsResult`. Row numbers are 1-based
     line numbers (header = line 1; first data row = 2). Rules and exact codes:
     - empty input → `CSV_EMPTY`
     - missing/extra columns → `CSV_MISSING_COLUMNS` (message lists them)
     - `time_start`/`time_end` not `HH:MM` → `CSV_BAD_TIME`
     - `time_end <= time_start` → `CSV_BAD_TIME_RANGE`
     - `count` not a non-negative integer → `CSV_BAD_COUNT`
     - `vehicle_class` not in the 8 ids → `CSV_UNKNOWN_CLASS` (message lists
       the valid ones)
     - `turn` not in `L, T, R` → `CSV_BAD_TURN`
     - more than one distinct `intersection_id` →
       `CSV_MULTIPLE_INTERSECTIONS` (one project = one intersection)
     - same `(intersection_id, approach, turn, vehicle_class, window)`
       overlapping another row's window → `CSV_OVERLAP` (message shows both
       windows)
     - a `turn` value `U` must hit `CSV_BAD_TURN` (U-turns are not modeled —
       `--no-turnarounds`).
  4. Tests: one valid mini-CSV (3 rows) parses with correct seconds conversion;
     **one test per error code** using the sample lines below verbatim:
     `SUV,x` column set; `07:3` time; `08:00->07:30` range; `-3` count;
     `jeep` class; `U` turn; two ids; `07:00-08:00` vs `07:30-08:30` overlap.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_csv_parse.py -q`
- **Expected:** `9 passed` (or more if you split further). Every error case
  yields `ok=False` and its code present.
- **Do NOT touch:** `flows.py` internals beyond what a later task lists.

---

### Task 2.2 — Counts storage + periods + gap policy

- **Goal:** persist counts; assign bins to periods (AM peak / midday / PM peak
  / night); refuse to invent missing data.
- **Files:** `backend/app/demand/store.py`, `backend/tests/test_store.py`;
  extend `backend/app/config.py` with `PERIODS` (documented below).
- **Steps:**
  1. In `config.py`:
     `PERIODS = [("am_peak", "AM Peak", "07:00", "09:00"), ("midday",
     "Midday", "11:00", "14:00"), ("pm_peak", "PM Peak", "17:00", "19:00"),
     ("night", "Night", "22:00", "06:00")]` with the comment
     `# GUESS boundaries — needs human confirmation (OPEN_QUESTIONS #2);
     night wraps midnight`.
  2. `save_counts(project_dir: Path, csv_text: str) -> CountsResult` — run the
     strict parser; if `ok`, write `demand/counts.csv` (raw) and
     `demand/counts.json` (rows as plain dicts). If not ok, write nothing and
     return the errors.
     `load_counts(project_dir) -> CountsResult | None`.
  3. `def period_summary(counts: CountsResult) -> list[PeriodSummary]`:
     - A bin (row window) belongs to a period if it overlaps > 50% of the bin's
       minutes (tie → the earlier period in `PERIODS` order). The night period
       wraps midnight (22:00→06:00 = 8 h, 22:00–24:00 + 00:00–06:00).
     - Period with **no** overlapping rows → `status="no_data"` (optimizer must
       refuse it — AGENTS §7 stop-and-ask).
     - Any overlapping rows → `status="complete"`; report
       `covered_minutes` (honest coverage, not the nominal window).
     - Movement gaps: a `(approach, turn, class)` with no row inside a
       covered bin is treated as **0** and appended to `assumed_zero` as
       `"N/T/car"` strings — labeled, never silently invented.
     - `total_vehicles` = sum of counts of rows assigned to the period.
  4. Tests: bins 07–08 + 08–09 → am_peak with `covered_minutes=120`; a bin
     22:00–23:00 → night; a bin 09:30–10:30 → belongs to NO period (assert
     it is reported in a returned `unassigned_bins` list); empty counts →
     all periods `no_data`; a midday bin present for N/T/car but missing for
     N/L/car → `assumed_zero` contains `N/L/car`.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_store.py -q`
- **Expected:** `5+ passed`.
- **Do NOT touch:** `csv_parse.py` rules.

---

### Task 2.3 — Period flows (counts → SUMO flows per period)

- **Goal:** produce one flows file per period: warm-up + capped evaluation
  slice at the period's average rates.
- **Files:** extend `backend/app/demand/flows.py` with
  `build_period_flows(...)`, `backend/tests/test_flows_period.py`.
- **Steps:**
  1. Signature: `build_period_flows(net, junction_id, rows: list[CountsRow],
     period: tuple, warmup_s: int, eval_s: int, out_path: Path,
     approach_map: dict[str, str] = {}) -> Path`.
  2. Rate per `(approach, turn, class)` = `sum(counts of assigned rows) * 3600
     / covered_seconds` (use actual covered minutes from 2.2, not the nominal
     window). `number = round(rate * (warmup_s + eval_s) / 3600)`; flows span
     `begin=0, end=warmup_s + eval_s` (uniform rate incl. warm-up; metrics are
     filtered to `depart >= warmup_s`).
  3. Apply `approach_map` before label lookup (CSV `NE` → net label `N`).
     Unknown label after mapping → `FlowBuildError` listing valid labels and
     the mapping-step hint (this powers the API's `approach_map`).
  4. Extend the Phase-1 `build_flows` internals by reuse (same XML writer,
     different numbers) — do not copy-paste the writer.
  5. Tests: with two 1-h bins of 300 and 100 vehicles and `eval_s=1800,
     warmup_s=300`, `number == round(200 * 2100/3600) == 117` (show this
     arithmetic in the test); night-wrapping rows sum correctly; `approach_map
     = {"NE": "N"}` makes rows with approach `NE` work; unmapped approach
     raises with both the valid labels and the hint.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_flows_period.py -q`
- **Expected:** `4 passed`.
- **Do NOT touch:** Phase-2.2 store, optimizer files (they come next).

---

### Task 2.4 — PCU weights and saturation flow (GUESS-labeled)

- **Goal:** Webster needs PCU; values must be explicit, all-GUESS, one place.
- **Files:** extend `backend/app/vehicle_params.py`, test
  `backend/tests/test_pcu.py`.
- **Steps:**
  1. Add to `vehicle_params.py`:
     - `PCU = {"car": 1.0, "suv": 1.0, "jeepney": 1.5, "bus": 2.5,
       "truck": 2.0, "motorcycle": 0.5, "tricycle": 0.75, "ebike": 0.5}` —
       every value commented `# GUESS — TODO: replace with cited source
       (e.g. DPWH manual / local study) and record it in
       docs/assumptions.md` (AGENTS §6 forbids inventing these silently).
     - `SATURATION_FLOW_VPH_PER_LANE = 1800.0` — same GUESS/TODO treatment.
  2. Test: `PCU` keys == the 8 class ids exactly; all values > 0;
     saturation flow > 0.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_pcu.py -q`
- **Expected:** `1-2 passed`.
- **Do NOT touch:** any other module.

---

### Task 2.5 — Webster two-phase baseline

- **Goal:** compute cycle + green split from PCU flows; unit-test against a
  hand-worked example.
- **Files:** `backend/app/optimize/webster.py`,
  `backend/tests/test_webster.py`.
- **Steps:**
  1. `def pcu_rates_by_approach(rows, covered_seconds) -> dict[label, pcu_vph]`
     — rate per approach (all turns, all classes) × PCU summed.
  2. `def webster_two_phase(pcu_by_approach: dict, lanes_by_approach: dict,
     cfg) -> TimingPlan`:
     - `y_NS = max(pcu_N / lanes_N, pcu_S / lanes_S) / SATURATION_FLOW`;
       same for EW (missing approaches count as 0).
     - `Y = y_NS + y_ew`; if `Y >= 0.97` → raise `WebsterUnsatError` (caller
       clamps to `MAX_CYCLE_S` and flags `saturated: true`).
     - Lost time `L = 2 * (YELLOW_S + ALL_RED_S)` (8.0 s with defaults).
     - `C = (1.5 * L + 5) / (1 - Y)`, clamped to `[MIN_CYCLE_S, MAX_CYCLE_S]`.
     - `G = C - L`; `g_NS = round(G * y_NS / Y)`, `g_EW = G - g_NS`, then
       clamp both to `>= MIN_GREEN_S` (recompute the other side so the cycle
       stays consistent).
     - Return `TimingPlan(cycle_s=g_NS+g_EW+L rounded, yellow_s, all_red_s,
       phases=[{street:"NS", green_s:g_NS, left_turns:"permitted"},
       {street:"EW", green_s:g_EW, left_turns:"permitted"}], ...)`.
  3. Unit test with the worked example (put the arithmetic in comments):
     sat 1800, 1 lane everywhere, `N=800, S=600, E=400, W=300` pcu/h →
     `y_NS = 0.4444, y_EW = 0.2222, Y = 0.6667, L = 8` →
     `C = (12 + 5) / 0.3333 = 51.0`; `G = 43` → `g_NS = 28.7 → 29`,
     `g_EW = 14`. Assert `|cycle - 51| <= 1`, `|g_NS - 29| <= 1`,
     `|g_EW - 14| <= 1`.
     Also test: tiny EW demand clamps EW to `MIN_GREEN_S`; `Y >= 0.97` raises.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_webster.py -q`
- **Expected:** `3-4 passed`.
- **Do NOT touch:** candidates/search (next task).

---

### Task 2.6 — Candidate generator (bounded grid) + plan validation

- **Goal:** a small, capped, ordered candidate set around the Webster plan.
- **Files:** `backend/app/optimize/candidates.py`,
  `backend/tests/test_candidates.py`.
- **Steps:**
  1. `def generate_candidates(webster_plan, cfg, max_n: int) ->
     list[TimingPlan]`:
     - Cycles: `unique(clamp(C_w ± 20 step 10, MIN_CYCLE_S..MAX_CYCLE_S))`.
     - Splits: factor `s ∈ {0.8, 0.9, 1.0, 1.1, 1.2}` applied to the NS share
       (`g_NS = round(G * s * y_NS / Y)`, EW = rest, both `>= MIN_GREEN_S`).
     - Deduplicate identical `(cycle, g_NS)`; always include the Webster plan
       itself; order by `|C - C_w| + |s - 1|`; cut at `max_n`
       (`cfg.MAX_CANDIDATES = 40` — add to config with the AGENTS §11 comment).
  2. `def validate_plan(plan, cfg) -> list[str]` — errors if any green
     `< MIN_GREEN_S` or cycle `> MAX_CYCLE_S` or cycle `< MIN_CYCLE_S`.
  3. Tests: with the Task-2.5 plan → ≤ 40 candidates, every one passes
     `validate_plan`, the Webster plan is present, no duplicate
     `(cycle, g_NS)`, and `max_n=5` truncates to the 5 nearest.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_candidates.py -q`
- **Expected:** `4 passed`.
- **Do NOT touch:** `webster.py`.

---

### Task 2.7 — TLS program writer (signal override + enforcer variant net)

- **Goal:** make the optimizer able to *apply* any `TimingPlan` to the network:
  override an existing signal, or convert an unsignalized junction into a
  two-phase signal (this is how enforcer plans are simulated).
- **Files:** `backend/app/optimize/tls.py`,
  `backend/tests/test_tls.py`.
- **Steps:**
  1. `def read_tls_meta(net_path, junction_id) -> dict` — ElementTree-parse
     the `.net.xml`: the junction's `type`, its `<tlLogic>` `id` + `programID`
     (take the first), and every `<connection ... tl="ID" linkIndex="N">` as
     `link_index -> from_edge_id`.
  2. `def junction_type(net_path, junction_id) -> str` —
     `traffic_light | priority | ...` (plain reader).
  3. `def write_program_additional(net_path, junction_id, plan, out_path) ->
     Path` — build 6 phases over the link indices: NS green (`G` where the
     link's from-edge is an N/S approach, else `r`), NS yellow (`y`/`r`),
     all-red (`r`×), EW green, EW yellow, all-red; durations
     `[g_NS, YELLOW_S, ALL_RED_S, g_EW, YELLOW_S, ALL_RED_S]`. Write
     `<additional><tlLogic type="static" programID="<the one read from the
     net>">…</tlLogic></additional>` — using the SAME programID overrides the
     loaded program (no switching needed). Assert every state string length ==
     number of controlled links.
  4. `def set_junction_type(plain_prefix: Path, junction_id: str, jtype: str,
     workdir: Path) -> Path` — copy the plain files into `workdir`, set
     `type` on the junction in `<prefix>.nod.xml`, rebuild with
     `rebuild_from_plain` into `workdir/net.net.xml`, return that path. (For
     `traffic_light` netconvert auto-creates a default program; for
     `priority`/`unregulated` remove any tll entries for that junction.)
  5. `def enforcer_net(net_path, plain_prefix, junction_id, workdir) -> dict`
     — if the junction is already `traffic_light`, use the net as-is;
     otherwise `set_junction_type(..., "traffic_light", ...)`; return
     `{"net_path": …, "meta": read_tls_meta(...)}`.
  6. Tests: (a) `write_program_additional` on the fixture (record its junction
     type from Phase 1; if the fixture is `priority`, first make a
     `traffic_light` variant via `set_junction_type` — then test (a) on that
     variant): 6 phases, state length == link count, NS links are `G` in
     phase 0, durations match the plan; (b) `set_junction_type` → rebuilt net
     has the new type; (c) `enforcer_net` returns a usable meta for both
     branch types.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_tls.py -q`
- **Expected:** `3+ passed` (each netconvert rebuild ≈ 1 s — acceptable).
- **Do NOT touch:** `webster.py`, `candidates.py`, `run.py`.

---

### Task 2.8 — Before/baseline scenario setup

- **Goal:** define what "before" means for each junction type and wire up
  scenario configs for evaluation.
- **Files:** `backend/app/optimize/baseline.py`,
  `backend/tests/test_baseline.py`.
- **Steps:**
  1. `def before_scenario(net_path, junction_id) -> Scenario` where
     `Scenario(net_path, additional_paths: list[Path], label: str)`:
     signalized → the net **as imported** (its existing OSM program — no
     override); priority/unregulated → the net as-is (no TLS at all). Label
     `"before"`.
  2. `def candidate_scenario(net_path, plain_prefix, junction_id, plan,
     workdir) -> Scenario`: signalized → net + `write_program_additional`;
     else → `enforcer_net` variant + `write_program_additional` on the variant
     (label `"enforcer"`). Same two-phase plan in both cases.
  3. Tests: fixture (whatever type Phase 1 recorded): `before_scenario` adds no
     additional files; `candidate_scenario` yields exactly one additional file
     whose tlLogic id matches the net; the opposite branch is tested by
     forcing the junction type with `set_junction_type` first (if the fixture
     is signalized, make a priority variant and vice versa).
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_baseline.py -q`
- **Expected:** `2-3 passed`.
- **Do NOT touch:** `tls.py` internals.

---

### Task 2.9 — Evaluation runner + objective score + variance

- **Goal:** score one candidate across seeds; pure, testable math.
- **Files:** `backend/app/optimize/evaluate.py`,
  `backend/tests/test_evaluate.py`.
- **Steps:**
  1. `def compute_score(metrics: dict, weights: dict) -> float` —
     `w1*avg_delay_s + w2*avg_queue_veh - w3*throughput_vph` (AGENTS §9).
     Pure function.
  2. `def evaluate_plan(runner, scenario: Scenario, routes_path: Path, seed,
     warmup_s, eval_s, end_s, net_path, junction_id, weights, cache=None) ->
     dict` — one run + `summarize` + `compute_score`; consult `cache` before
     running (see 2.10; `cache=None` means no caching).
  3. `def evaluate_across_seeds(runner, scenario, routes_path, seeds, …,
     cache=None) -> dict` — per-seed metrics + `score_mean`,
     `score_std` (sample standard deviation), `weights` stored inside the
     result (AGENTS §9: the chosen objective is stored with every result).
  4. Tests with a **fake runner** (no SUMO): seeded canned metrics, e.g. seed 3
     → avg_delay 20, queue 5, throughput 900; seed 7 → 40, 10, 800; weights
     `{1,1,0.05}` → scores `20+5-45 = -20` and `40+10-40 = 10` → mean `-5`,
     std `15` (state this arithmetic in comments and assert it); a second call
     with the same inputs and a counting cache stub hits the cache and never
     calls the runner.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_evaluate.py -q`
- **Expected:** `3 passed`.
- **Do NOT touch:** `metrics.py`.

---

### Task 2.10 — Run cache (SQLite)

- **Goal:** never repeat an identical SUMO run (AGENTS §11).
- **Files:** `backend/app/optimize/cache.py`,
  `backend/tests/test_cache.py`.
- **Steps:**
  1. SQLite at `data/cache.db`, table `runs(key TEXT PRIMARY KEY, payload
     TEXT, created_at TEXT)`; `PRAGMA journal_mode=WAL`.
  2. `def make_key(net_path, routes_path, additional_paths: list, seed, end_s)
     -> str` — sha256 over: each file's bytes (in a fixed order), the seed,
     the end time. Missing additional file contributes `b""`.
  3. `class RunCache` with `get(key) -> dict | None` and `put(key, payload)`.
  4. Tests (tmp db): put/get roundtrip; different seed → different key; same
     files → same key across calls.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_cache.py -q`
- **Expected:** `3 passed`.
- **Do NOT touch:** `evaluate.py` signature (it already takes `cache=`).

---

### Task 2.11 — GEH validation

- **Goal:** compare simulated vs uploaded counts honestly (AGENTS §10).
- **Files:** `backend/app/optimize/geh.py`, `backend/tests/test_geh.py`.
- **Steps:**
  1. `def geh(sim: float, obs: float) -> float` —
     `sqrt(2*(sim-obs)**2 / (sim+obs))`; `0.0` when both are 0; raises on
     negative inputs.
  2. `def geh_report(sim_pairs: dict, obs_pairs: dict, eval_s,
     covered_seconds) -> dict`:
     - Keys are `(approach, turn)`. Simulated = completed counts from
       vehroute scaled: `sim_pair * covered_seconds / eval_s` is NOT applied —
       compare at eval-window scale: `obs_eval = obs_total *
       eval_s / covered_seconds` (uploaded totals rescaled to the same window
       the sim measured). State this in a comment.
     - Status: ≥ 85% of pairs with GEH < 5 → `"matches"`; pairs exist but
       below → `"does_not_match"`; no pairs → `"no_data"`.
     - Report `pct_under_5` and every pair with its values.
  3. Tests: `geh(100, 100) == 0`; `abs(geh(100, 80) - 2.108) < 0.01`
     (show the arithmetic); `geh(0, 0) == 0`; a report of 5 pairs where 4 have
     GEH < 5 → `"matches"`; 3 of 5 → `"does_not_match"`; empty → `"no_data"`.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_geh.py -q`
- **Expected:** `6+ passed`.
- **Do NOT touch:** `evaluate.py`.

---

### Task 2.12 — Optimizer orchestration + headless CLI

- **Goal:** per period: before vs candidates → best plan, before/after metrics
  with variance, GEH — all from one command.
- **Files:** `backend/app/optimize/optimizer.py`,
  `scripts/optimize_headless.py`,
  `backend/tests/fixtures/make_counts_full.py` (generator) +
  `backend/tests/fixtures/counts_full.csv` (committed output),
  `backend/tests/test_optimizer.py`.
- **Steps:**
  1. Fixture generator `make_counts_full.py`: writes `counts_full.csv` from
     `demand_sample.csv` replicated into 8 one-hour bins — 07 & 08 (AM, ×1.0),
     12 & 13 (midday, ×0.6), 17 & 18 (PM, ×1.2), 22 & 23 (night, ×0.2) —
     counts as `int(round(base * factor))`, everything else identical.
  2. `def optimize_period(net_path, plain_prefix, junction_id, counts_rows,
     period, cfg, cache, runner=None) -> dict`:
     - Rows assigned to the period (2.2 rules); `no_data` → return
       `{"status": "no_data", "message": "no counts for period … — provide
       data (AGENTS §7: do not invent demand)"}`.
     - Build period flows (2.3) once; evaluate `before` (2.8) across
       `cfg.SEEDS`; compute Webster plan (2.5; on `WebsterUnsatError` clamp to
       `MAX_CYCLE_S`, flag `saturated`); generate candidates (2.6); evaluate
     each across seeds with the cache; pick the **lowest mean score**.
     - Assemble: `before`, `after`, `plan`, `candidates_top10`
       (sorted list of `{plan, score_mean, score_std}`), `weights`,
       `seeds`, `wall_time_s`, `cache_hits`, `validation: geh_report(...)`.
     - Sanity: if `after.score_mean > before.score_mean`, add
       `"warning": "no candidate improved on the before scenario — inspect
       demand, caps, and the network"` (never hide it, never fake it).
  3. `scripts/optimize_headless.py` — args `--osm` (default fixture), `--csv`
     (default `counts_full.csv`), `--period all|<id>`, `--out` (default
     `data\tmp\opt1`), `--seeds` (default all of `cfg.SEEDS`). Runs every
     requested complete period; prints per period: window, before/after
     `avg_delay_s / avg_queue_veh / throughput_vph` with score ± std, the
     chosen plan line (`NS 29s / EW 14s / cycle 51s`), GEH status, warnings;
     writes `results.json` (the full dict per period) into `--out`.
  4. Unit test with a fake runner: `optimize_period` picks the lowest-score
     candidate, includes `weights` in the output, and returns `no_data` for a
     period with no rows.
- **Verify:**
  ```
  .venv\Scripts\python.exe scripts\optimize_headless.py --osm backend\tests\fixtures\crossing.osm.xml --csv backend\tests\fixtures\counts_full.csv --out data\tmp\opt1
  ```
- **Expected:** exit 0; three complete periods optimized (AM/midday/PM; night
  bin only covers 2 h but is still `complete` with `covered_minutes: 120` —
  it optimizes too; if only 4 bins exist, all 4 periods report), before/after
  printed with real numbers, `results.json` valid JSON, wall time a few
  minutes at most. **Record the AM-peak before/after line in the commit
  message.** Then run the whole backend suite:
  `.venv\Scripts\python.exe -m pytest backend\tests -q` → green.
- **Do NOT touch:** `api/`, anything Phase-3.

---

### Task 2.13 — Human-executable plan text

- **Goal:** the AGENTS §9 plan formats, generated from results, printable.
- **Files:** `backend/app/plans/generate.py`,
  `backend/tests/test_plans.py`.
- **Steps:**
  1. `def plan_header(name, window, period_label) -> str` —
     `Intersection: {name}` / `Period: {window} ({label})`.
  2. `def enforcer_plan_text(period_result) -> str`:
     ```
     Intersection: <name>
     Period: 07:00-09:00 (AM Peak)
       Phase 1: Hold North-South traffic {g_NS} seconds (left turns allowed)
       Phase 2: Hold East-West traffic {g_EW} seconds
       Cycle: {cycle} seconds + {YELLOW+ALL_RED} seconds clearance per change
     Expected: avg delay {before.avg_delay_s:.0f}s -> {after.avg_delay_s:.0f}s (simulated)
     ```
  3. `def signalized_plan_text(period_result) -> str` — same numbers framed as
     signal timing (`Phase 1: Green to North-South {g}s (+{yellow}s yellow,
     {all_red}s all-red)` …).
  4. Both end with:
     `Source: microsimulation (SUMO) — simulated estimate, not a field
     measurement.` and `Validation: {GEH status} ({pct_under_5:.0f}% of
     movements GEH<5)` and `Objective: min w1*avg_delay + w2*avg_queue -
     w3*throughput, weights {w1,w2,w3}` (AGENTS §9: objective stored with
     every result; §10: validation visible).
  5. `def plans_payload(optimize_result, project_name) -> dict` —
     `{plans: [{period_id, period_label, window, kind, plan, text,
     before, after, improvement, validation, …}]}` reusing field names from
     `docs/api.md` `PlanOutput` (this is what the API and demo mode will
     return — keep names identical).
  6. Tests: with a canned `period_result` (write the dict literally in the
     test): enforcer text contains `Hold North-South traffic 29 seconds
     (left turns allowed)` and `Cycle: 51 seconds + 4 seconds clearance per
     change` and `(simulated)`; signalized text contains `Green to
     North-South`; both contain `simulated estimate` and the GEH line;
     `plans_payload` keys match `PlanOutput`.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_plans.py -q`
- **Expected:** `4+ passed`.
- **Do NOT touch:** `optimizer.py` internals.

---

## Phase 2 is done when

- The strict validator rejects every malformed case it should.
- `scripts/optimize_headless.py` runs the committed fixture end-to-end and
  prints before/after per period with variance across ≥ 3 seeds.
- GEH status is computed and shown; `no_data` periods are refused, not filled.
- An unsignalized variant of the fixture yields an enforcer plan in the exact
  AGENTS §9 format (test this by flipping the junction type with
  `set_junction_type` in a scratch run and recording the output).
- Every result stores its weights and objective; the cache demonstrably
  prevents a second identical run (run the CLI twice, compare `cache_hits`).
- The full pytest suite is green.
