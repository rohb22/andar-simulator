# Phase 2 — Demand and optimization, headless

> Prerequisite: **Phase 1 fully green.** Execution rules: see the top of
> `docs/tasks/phase-1.md` — they apply identically here. Extra rule: import
> from Phase-1 modules; never re-implement something that already exists
> (`flows.py`, `network.py`, `metrics.py`, `run.py`).
>
> **Reality note (2026-12-07, from the human):** the real count data is
> expected to be extremely simple — total vehicle count per time bin (possibly
> per approach/lane), with **no turn breakdown and no vehicle-class
> breakdown**. The pipeline therefore treats the simple format as a
> first-class input: missing dimensions are filled by **labeled, editable
> assumptions** (AGENTS §7 allows defaults only when labeled). The full
> per-approach × turn × class format stays supported for richer data and is
> what the test fixtures use for exact-math tests.
> Honesty rules: every inferred dimension appears in an `assumptions` list;
> GEH is computed at the data's OWN granularity, never finer.

---

### Task 2.1 — Strict counts-CSV parser and validator (two schemas)

- **Goal:** validate the AGENTS §7 full format AND the simple formats;
  collect ALL row errors, not just the first.
- **Files:** `backend/app/demand/csv_parse.py`, `backend/tests/test_csv_parse.py`,
  `backend/tests/fixtures/demand_simple.csv`,
  `backend/tests/fixtures/demand_simple_approach.csv`.
- **Steps:**
  1. Schema detection by header (order-insensitive), with a **header alias
     map** for demo robustness (demo-day data is UNSEEN — load what they
     bring): `count|vehicles|volume|cars → count`,
     `time_start|start|from|begin → time_start`,
     `time_end|end|to → time_end`, `approach|direction|lane → approach`,
     `location|detector|camera → location`. If aliases fully resolve the
     header, proceed and record the mapping in `CountsResult.notes`; if not
     → `CSV_MISSING_COLUMNS` whose message lists the accepted schemas.
     - `full`: `intersection_id, approach, turn, time_start, time_end,
       vehicle_class, count`
     - `simple_approach`: `time_start, time_end, approach, count` (an extra
       optional `location` column is allowed — informational, recorded in
       `CountsResult.notes`)
     - `simple_intersection`: `time_start, time_end, count` (approach /
       location columns, if present, are informational only)
     **Lane-row semantics (simple formats only):** real counts may arrive
     per-lane/per-detector — multiple rows for the same `(approach | None,
     exact window)` are **aggregated (summed)** into one row, never an
     overlap error; only *partially overlapping* windows (e.g. 07:00-08:00
     vs 07:30-08:30) raise `CSV_OVERLAP`. The full format keeps its strict
     overlap errors.
  2. `class CsvError(code, row, message)`; `class CountsRow(intersection_id |
     None, approach, turn, time_start_s, time_end_s, vehicle_class, count)`;
     `class CountsResult(ok, errors, intersection_id, format, rows,
     classes_present, notes)`. `format ∈ {"full", "simple_approach",
     "simple_intersection"}`. For simple formats: `intersection_id=None`,
     `classes_present=["car"]`.
  3. Shared time/count rules (all formats): empty input → `CSV_EMPTY`;
     `time_start`/`time_end` not `HH:MM` → `CSV_BAD_TIME` (**exception:**
     `time_end` may be `24:00` = 86400 s, end of day; `time_start` may not);
     `time_end <= time_start` → `CSV_BAD_TIME_RANGE`; count not a
     non-negative integer → `CSV_BAD_COUNT`. Row numbers are 1-based lines
     (header = line 1).
  4. `full`-only rules (unchanged from before): missing/extra columns →
     `CSV_MISSING_COLUMNS`; unknown class → `CSV_UNKNOWN_CLASS` (message
     lists the 8 valid ids); turn not in `L, T, R` → `CSV_BAD_TURN`;
     multiple distinct `intersection_id` → `CSV_MULTIPLE_INTERSECTIONS`;
     overlapping windows for the same `(intersection_id, approach, turn,
     vehicle_class)` → `CSV_OVERLAP`.
  5. `simple`-only rules: *partially* overlapping windows for the same
     `(approach | None)` → `CSV_OVERLAP` (exact-window duplicate rows are
     summed as lane rows — see step 1); empty/blank approach value in
     `simple_approach` → `CSV_EMPTY_APPROACH`.
  6. Create the two committed fixtures with EXACTLY:
     `demand_simple.csv`:
     ```
     time_start,time_end,count
     07:00,08:00,300
     08:00,09:00,300
     12:00,13:00,180
     13:00,14:00,180
     17:00,18:00,360
     18:00,19:00,360
     22:00,23:00,60
     ```
     `demand_simple_approach.csv`:
     ```
     time_start,time_end,approach,count
     07:00,08:00,N,300
     07:00,08:00,S,280
     07:00,08:00,E,220
     07:00,08:00,W,220
     17:00,18:00,N,360
     17:00,18:00,S,340
     17:00,18:00,E,260
     17:00,18:00,W,260
     ```
  7. Tests: the previous full-format cases (valid mini-CSV; one per error
     code: missing column, bad time, bad range, negative count, unknown
     class, `U` turn, two intersection ids, overlap) PLUS simple cases:
     valid `simple_intersection` parses with correct totals; valid
     `simple_approach`; `24:00` end accepted; garbage header →
     `CSV_MISSING_COLUMNS`; partially overlapping windows in simple →
     `CSV_OVERLAP`; blank approach → `CSV_EMPTY_APPROACH`; header aliases
     (`vehicles`, `start`, `to`) resolve with a `notes` entry; two
     exact-duplicate lane rows for (N, 07:00-08:00) sum into one row.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_csv_parse.py -q`
- **Expected:** `19+ passed`. Every error case yields `ok=False` with its code.
- **Do NOT touch:** `flows.py` internals beyond what a later task lists.

---

### Task 2.2 — Counts storage + periods + gap policy

- **Goal:** persist counts (with their format); assign bins to periods;
  refuse to invent missing data.
- **Files:** `backend/app/demand/store.py`, `backend/tests/test_store.py`;
  extend `backend/app/config.py` with `PERIODS`.
- **Steps:**
  1. In `config.py`:
     `PERIODS = [("am_peak", "AM Peak", "07:00", "09:00"), ("midday",
     "Midday", "11:00", "14:00"), ("pm_peak", "PM Peak", "17:00", "19:00"),
     ("night", "Night", "22:00", "06:00")]` with the comment
     `# GUESS boundaries — needs human confirmation (OPEN_QUESTIONS #2);
     night wraps midnight`.
  2. `save_counts(project_dir, csv_text) -> CountsResult` — strict parse; if
     `ok`, write `demand/counts.csv` (raw) and `demand/counts.json` (rows as
     plain dicts, **including `format`**). If not ok, write nothing, return
     errors. `load_counts(project_dir) -> CountsResult | None`.
  3. `period_summary(counts) -> list[PeriodSummary]` — unchanged rules:
     a bin belongs to a period when >50% of its minutes overlap (tie →
     earlier period; night wraps midnight); no overlapping rows →
     `no_data`; any overlap → `complete` with honest `covered_minutes`;
     movement gaps inside covered bins → `assumed_zero` strings; rows
     outside every period → `unassigned_bins` (reported, not dropped).
     `total_vehicles` = sum of assigned row counts.
  4. Tests: same as before (am_peak coverage 120 min; night wrap;
     unassigned bin; all-no_data on empty; assumed_zero) + a new one:
     saving a `simple_intersection` upload persists `format`.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_store.py -q`
- **Expected:** `6+ passed`.
- **Do NOT touch:** `csv_parse.py` rules.

---

### Task 2.3 — Demand expansion: simple → full, with labeled assumptions

- **Goal:** turn simple counts into full-format rows WITHOUT silently
  inventing anything: every inferred dimension is emitted in an
  `assumptions` list that the UI shows, the results carry, and the plan text
  repeats. This is the module that makes the realistic ANDAR data usable.
- **Files:** `backend/app/demand/expand.py`, `backend/tests/test_expand.py`;
  extend `backend/app/config.py` with the three constants below.
- **Steps:**
  1. Config additions (each with its comment):
     - `ASSUMED_TURN_SPLIT = {"T": 0.70, "R": 0.15, "L": 0.15}` —
       `# GUESS — no turn breakdown in simple counts; user-editable in the
       demand page (OPEN_QUESTIONS #16)`
     - `ASSUME_PH_MIX_DEFAULT = False` — `# all counted vehicles simulated
       as 'car' by default; a PH mix would be an invented default`
     - `PH_MIX_GUESS = {"car": 0.40, "suv": 0.05, "jeepney": 0.10,
       "bus": 0.02, "truck": 0.03, "motorcycle": 0.35, "tricycle": 0.03,
       "ebike": 0.02}` — `# GUESS sums to 1.00 — TODO: cite a PH source and
       update docs/assumptions.md (AGENTS §6)`
  2. `def largest_remainder(total: int, weights: dict[str, float]) ->
     dict[str, int]` — exact-sum allocation (fractions compared by
     descending remainder; deterministic; document the tie rule in the
     docstring). Pure function.
  3. `class Assumption(kind, detail, editable, values: dict | None)` with
     kinds exactly: `"class_all_car" | "class_mix" | "turn_split" |
     "approach_split" | "counts_unit"`.
  4. `def expand_counts(counts: CountsResult, available_approaches:
     list[str], turn_split: dict | None = None, assume_ph_mix: bool | None
     = None, counts_unit: str = "vehicles") -> ExpandedCounts(rows:
     list[CountsRow], assumptions: list[Assumption], format: str)`:
     - `counts_unit="vph"`: each row's count is FIRST converted to
       vehicles-in-bin (`round(count * bin_seconds / 3600)`) → append
       `Assumption("counts_unit", "counts given as veh/h — converted to
       vehicles per bin", editable=True, values={"unit": "vph"})`. The
       default `"vehicles"` needs no extra assumption (D12).
     - `format == "full"` → rows pass through unchanged, `assumptions=[]`.
     - `simple_intersection` → each bin's count is split **evenly** across
       `available_approaches` (largest_remainder, exact sum) → append
       `Assumption("approach_split", "no approach column in data — totals
       split evenly across approaches", editable=False, values=None)`.
     - `simple_approach` → rows are already per approach (labels are
       validated in the flows step via `approach_map`).
     - Both simple formats → per (approach, bin): split the count by the
       turn split (`turn_split` override or `ASSUMED_TURN_SPLIT`) → append
       `Assumption("turn_split", "no turn breakdown in data — assumed
       split", editable=True, values=the split used)`.
     - Class: `assume_ph_mix` False (default) → every generated row is
       `vehicle_class="car"` → append
       `Assumption("class_all_car", "no class breakdown in data — all
       counted vehicles simulated as 'car'", editable=False)`; True →
       split per `PH_MIX_GUESS` → append
       `Assumption("class_mix", "counts split into an assumed PH vehicle
       mix (GUESS — pending citation)", editable=True, values=the mix)`.
     - Generated rows are full-format `CountsRow`s (`intersection_id=None`)
       — everything downstream (flows, Webster, optimizer) is unchanged.
  5. Tests: **sum preservation** — total vehicles across expanded rows ==
     original counts for both simple fixtures (this is the key property);
     `largest_remainder(1, {"a": .5, "b": .5})` returns exactly one 1 and
     one 0, deterministically (document which); turn-split override is
     honored and reported; PH mix on/off produce the right `Assumption`
     kinds; `full` passthrough yields empty assumptions; simple rows keep
     their original time windows; `counts_unit="vph"` converts a 15-min
     bin of 300 vph to 75 vehicles (show the arithmetic) and emits the
     `counts_unit` assumption.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_expand.py -q`
- **Expected:** `8+ passed`.
- **Do NOT touch:** `flows.py`, `csv_parse.py`.

---

### Task 2.4 — Period flows (expanded rows → SUMO flows per period)

- **Goal:** one flows file per period: warm-up + capped evaluation slice at
  the period's average rates. Input rows may be real full-format data or
  expanded simple data — identical downstream.
- **Files:** extend `backend/app/demand/flows.py` with
  `build_period_flows(...)`, `backend/tests/test_flows_period.py`.
- **Steps:**
  1. Signature: `build_period_flows(net, junction_id, rows: list[CountsRow],
     period: tuple, warmup_s: int, eval_s: int, out_path: Path,
     approach_map: dict[str, str] = {}) -> Path`.
  2. Rate per `(approach, turn, class)` = `sum(counts of assigned rows) *
     3600 / covered_seconds` (actual covered minutes, not the nominal
     window). `number = round(rate * (warmup_s + eval_s) / 3600)`; flows
     span `begin=0, end=warmup_s + eval_s` (uniform rate incl. warm-up;
     metrics filtered to `depart >= warmup_s`).
  3. Apply `approach_map` before label lookup (works for real and expanded
     rows alike). Unknown label after mapping → `FlowBuildError` listing
     valid labels + the mapping-step hint.
  4. Reuse the Phase-1 XML flow writer — do not copy-paste it.
  5. Tests: the exact-arithmetic case from before (two 1-h bins of 300 and
     100, `eval_s=1800, warmup_s=300` → `number == 117`; show the math in a
     comment); night-wrapping rows; `approach_map {"NE": "N"}` works;
     unmapped approach raises with labels + hint; **integration:** expand
     `demand_simple_approach.csv` via `expand_counts` (approaches from
     `junction_approaches` on the fixture net) and build AM flows — assert
     the file parses, route pairs exist, and total `number` across flows
     matches the expanded AM totals scaled to the window (±1 per group).
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_flows_period.py -q`
- **Expected:** `5+ passed`.
- **Do NOT touch:** `expand.py` internals, optimizer files (they come next).

---

### Task 2.5 — PCU weights and saturation flow (GUESS-labeled)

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

### Task 2.6 — Webster two-phase baseline

- **Goal:** compute cycle + green split from PCU flows; unit-test against a
  hand-worked example.
- **Files:** `backend/app/optimize/webster.py`,
  `backend/tests/test_webster.py`.
- **Steps:**
  1. `def pcu_rates_by_approach(rows, covered_seconds) -> dict[label, pcu_vph]`
     — rate per approach (all turns, all classes) × PCU summed.
  2. `def webster_two_phase(pcu_by_approach: dict, lanes_by_approach: dict,
     cfg, fixed_cycle_s: int | None = None) -> TimingPlan`:
     - `y_NS = max(pcu_N / lanes_N, pcu_S / lanes_S) / SATURATION_FLOW`;
       same for EW (missing approaches count as 0).
     - `Y = y_NS + y_ew`; if `Y >= 0.97` (free cycle) or `Y >= 1.0`
       (fixed cycle) → raise `WebsterUnsatError` (caller clamps to
       `MAX_CYCLE_S` / reports `saturated: true`).
     - Lost time `L = 2 * (YELLOW_S + ALL_RED_S)` (8.0 s with defaults).
     - **Operator-fixed cycle (the ANDAR field workflow):** when
       `fixed_cycle_s` is given (e.g. 180), SKIP the cycle formula —
       validate `MIN_CYCLE_S <= fixed_cycle_s <= MAX_CYCLE_S`, set
       `C = fixed_cycle_s`, `cycle_source = "operator"`; otherwise
       `C = (1.5 * L + 5) / (1 - Y)` clamped to `[MIN_CYCLE_S, MAX_CYCLE_S]`
       with `cycle_source = "webster"`.
     - `G = C - L`; `g_NS = round(G * y_NS / Y)`, `g_EW = G - g_NS`, then
       clamp both to `>= MIN_GREEN_S` (recompute the other side so the
       cycle stays consistent). A fixed cycle too short for two minimum
       greens + L → raise `WebsterUnsatError` with a plain-language
       message (e.g. "cycle 60 s is too short for two minimum greens plus
       clearance").
     - Return `TimingPlan(cycle_s=g_NS+g_EW+L rounded, cycle_source=...,
       yellow_s, all_red_s, phases=[{street:"NS", green_s:g_NS,
       left_turns:"permitted"}, {street:"EW", green_s:g_EW,
       left_turns:"permitted"}], ...)`.
  3. Unit tests with worked examples (put the arithmetic in comments):
     - Free cycle: sat 1800, 1 lane everywhere, `N=800, S=600, E=400,
       W=300` pcu/h → `y_NS = 0.4444, y_EW = 0.2222, Y = 0.6667, L = 8` →
       `C = (12 + 5) / 0.3333 = 51.0`; `G = 43` → `g_NS = 28.7 → 29`,
       `g_EW = 14`. Assert `|cycle - 51| <= 1`, `|g_NS - 29| <= 1`,
       `|g_EW - 14| <= 1`, `cycle_source == "webster"`.
     - Operator cycle: same flows, `fixed_cycle_s=180` → `G = 172` →
       `g_NS = round(172 * 0.4444/0.6667) = 115`, `g_EW = 57`. Assert
       cycle == 180 exactly, `|g_NS - 115| <= 1`, `|g_EW - 57| <= 1`,
       `cycle_source == "operator"`.
     - Also test: tiny EW demand clamps EW to `MIN_GREEN_S`; a fixed cycle
       that cannot fit two minimum greens raises with the plain-language
       message; `Y >= 0.97` free-cycle raises.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_webster.py -q`
- **Expected:** `3-4 passed`.
- **Do NOT touch:** candidates/search (next task).

---

### Task 2.7 — Candidate generator (bounded grid) + plan validation

- **Goal:** a small, capped, ordered candidate set around the Webster plan.
- **Files:** `backend/app/optimize/candidates.py`,
  `backend/tests/test_candidates.py`.
- **Steps:**
  1. `def generate_candidates(webster_plan, cfg, max_n: int) ->
     list[TimingPlan]`:
     - Cycles: if `webster_plan.cycle_source == "operator"` the cycle is
       FIXED — the operator set it, so never vary it; only the split is
       searched. Otherwise: `unique(clamp(C_w ± 20 step 10,
       MIN_CYCLE_S..MAX_CYCLE_S))`.
     - Splits: factor `s ∈ {0.8, 0.9, 1.0, 1.1, 1.2}` applied to the NS share
       (`g_NS = round(G * s * y_NS / Y)`, EW = rest, both `>= MIN_GREEN_S`).
     - Deduplicate identical `(cycle, g_NS)`; always include the base plan
       itself; order by `|C - C_w| + |s - 1|`; cut at `max_n`
       (`cfg.MAX_CANDIDATES = 40` — add to config with the AGENTS §11
       comment).
  2. `def validate_plan(plan, cfg) -> list[str]` — errors if any green
     `< MIN_GREEN_S` or cycle outside `[MIN_CYCLE_S, MAX_CYCLE_S]`.
  3. Tests: ≤ 40 candidates, every one passes `validate_plan`, the Webster
     plan is present, no duplicate `(cycle, g_NS)`, and `max_n=5` truncates
     to the 5 nearest.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_candidates.py -q`
- **Expected:** `4 passed`.
- **Do NOT touch:** `webster.py`.

---

### Task 2.8 — TLS program writer (signal override + enforcer variant net)

- **Goal:** make the optimizer able to *apply* any `TimingPlan` to the
  network: override an existing signal, or convert an unsignalized junction
  into a two-phase signal (this is how enforcer plans are simulated).
- **Files:** `backend/app/optimize/tls.py`, `backend/tests/test_tls.py`.
- **Steps:**
  1. `def read_tls_meta(net_path, junction_id) -> dict` — ElementTree-parse
     the `.net.xml`: the junction's `type`, its `<tlLogic>` `id` +
     `programID` (take the first), and every
     `<connection ... tl="ID" linkIndex="N">` as `link_index ->
     from_edge_id`.
  2. `def junction_type(net_path, junction_id) -> str` —
     `traffic_light | priority | ...` (plain reader).
  3. `def write_program_additional(net_path, junction_id, plan, out_path) ->
     Path` — build 6 phases over the link indices: NS green (`G` for the
     street's through/right links, `g` for its LEFT-turn links — permissive
     lefts, assumptions C1; `r` for everything else), NS yellow (`y` for
     the street's links, `r` otherwise), all-red (`r`×), EW green, EW
     yellow, all-red; durations `[g_NS, YELLOW_S, ALL_RED_S, g_EW,
     YELLOW_S, ALL_RED_S]`. Write
     `<additional><tlLogic type="static" programID="andar_plan">…</tlLogic></additional>`
     — a FRESH programID (VERIFIED on SUMO 1.26, Task 2.13: an additional
     reusing the net's own (id, programID) is rejected with "Another logic
     with id … exists"; the last-loaded program is the active one, so no
     switching is needed). Classify each link's turn via `turn_pairs`
     (needs the connection's from AND to edge — extend `read_tls_meta` to
     carry both). Assert every state string length == number of controlled
     links.
  4. `def set_junction_type(plain_prefix, junction_id, jtype, workdir) ->
     Path` — copy the plain files into `workdir`, set `type` on the junction
     in `<prefix>.nod.xml`, rebuild with `rebuild_from_plain` into
     `workdir/net.net.xml`, return that path. (For `traffic_light`
     netconvert auto-creates a default program; for `priority`/
     `unregulated` remove any tll entries for that junction.)
  5. `def enforcer_net(net_path, plain_prefix, junction_id, workdir) -> dict`
     — if the junction is already `traffic_light`, use the net as-is;
     otherwise `set_junction_type(..., "traffic_light", ...)`; return
     `{"net_path": …, "meta": read_tls_meta(...)}`.
  6. Tests: the fixture junction is `priority` (recorded in Phase 1), so:
     (a) build a `traffic_light` variant via `set_junction_type`, then
     `write_program_additional` on it: 6 phases, state length == link
     count, programID is the fresh `andar_plan` (never the net's own),
     NS through/right links are `G` and NS left links are `g` in phase 0,
     durations match the plan; PLUS a short `sumo` smoke run (60 s) with
     the additional loaded — SUMO must exit 0 with no "Another logic"
     error (the original test suite never ran SUMO and missed exactly
     that);
     (b) `set_junction_type` back to `priority` yields a net whose junction
     has that type; (c) `enforcer_net` returns usable meta for both branch
     types.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_tls.py -q`
- **Expected:** `3+ passed` (each netconvert rebuild ≈ 1 s — acceptable).
- **Do NOT touch:** `webster.py`, `candidates.py`, `run.py`.

---

### Task 2.9 — Before/baseline scenario setup

- **Goal:** define what "before" means for each junction type and wire up
  scenario configs for evaluation.
- **Files:** `backend/app/optimize/baseline.py`,
  `backend/tests/test_baseline.py`.
- **Steps:**
  1. `def before_scenario(net_path, junction_id) -> Scenario` where
     `Scenario(net_path, additional_paths: list[Path], label: str)`:
     signalized → the net **as imported** (its existing program — no
     override); priority/unregulated → the net as-is (no TLS at all).
     Label `"before"`.
  2. `def candidate_scenario(net_path, plain_prefix, junction_id, plan,
     workdir) -> Scenario`: signalized → net +
     `write_program_additional`; else → `enforcer_net` variant +
     `write_program_additional` on the variant (label `"enforcer"`). Same
     two-phase plan in both cases.
  3. Tests: fixture (priority): `before_scenario` adds no additional files;
     `candidate_scenario` yields exactly one additional file on the
     enforcer variant net; the opposite branch is tested by forcing
     `traffic_light` first via `set_junction_type`.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_baseline.py -q`
- **Expected:** `2-3 passed`.
- **Do NOT touch:** `tls.py` internals.

---

### Task 2.10 — Evaluation runner + objective score + variance

- **Goal:** score one candidate across seeds; pure, testable math.
- **Files:** `backend/app/optimize/evaluate.py`,
  `backend/tests/test_evaluate.py`.
- **Steps:**
  1. `def compute_score(metrics: dict, weights: dict) -> float` —
     `w1*avg_delay_s + w2*avg_queue_veh - w3*throughput_vph` (AGENTS §9).
     Pure function.
  2. `def evaluate_plan(runner, scenario: Scenario, routes_path, seed,
     warmup_s, eval_s, end_s, net_path, junction_id, weights, cache=None)
     -> dict` — one run + `summarize` + `compute_score`; consult `cache`
     before running (`cache=None` means no caching).
  3. `def evaluate_across_seeds(runner, scenario, routes_path, seeds, …,
     cache=None) -> dict` — per-seed metrics + `score_mean`, `score_std`
     (sample standard deviation), `weights` stored inside the result
     (AGENTS §9: the chosen objective is stored with every result).
  4. Tests with a **fake runner** (no SUMO): canned metrics, e.g. seed 3 →
     avg_delay 20, queue 5, throughput 900; seed 7 → 40, 10, 800; weights
     `{1,1,0.05}` → scores `-20` and `10` → mean `-5`, sample std
     `sqrt((225 + 225) / 1) = sqrt(450) ≈ 21.213` (state this arithmetic in
     comments and assert to 2 decimals); a second call with the same inputs
     and a counting cache stub hits the cache and never calls the runner.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_evaluate.py -q`
- **Expected:** `3 passed`.
- **Do NOT touch:** `metrics.py`.

---

### Task 2.11 — Run cache (SQLite)

- **Goal:** never repeat an identical SUMO run (AGENTS §11).
- **Files:** `backend/app/optimize/cache.py`,
  `backend/tests/test_cache.py`.
- **Steps:**
  1. SQLite at `data/cache.db`, table `runs(key TEXT PRIMARY KEY, payload
     TEXT, created_at TEXT)`; `PRAGMA journal_mode=WAL`.
  2. `def make_key(net_path, routes_path, additional_paths: list, seed,
     end_s) -> str` — sha256 over: each file's bytes (fixed order), the
     seed, the end time. A missing additional file contributes `b""`.
  3. `class RunCache` with `get(key) -> dict | None` and `put(key, payload)`.
  4. Tests (tmp db): put/get roundtrip; different seed → different key;
     same files → same key across calls.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_cache.py -q`
- **Expected:** `3 passed`.
- **Do NOT touch:** `evaluate.py` signature (it already takes `cache=`).

---

### Task 2.12 — GEH validation at the data's own granularity

- **Goal:** compare simulated vs uploaded counts honestly (AGENTS §10) —
  never finer than the data actually is.
- **Files:** `backend/app/optimize/geh.py`, `backend/tests/test_geh.py`.
- **Steps:**
  1. `def geh(sim: float, obs: float) -> float` —
     `sqrt(2*(sim-obs)**2 / (sim+obs))`; `0.0` when both are 0; raises on
     negative inputs.
  2. `def geh_level(demand_format: str) -> str` — `"full"` → `"turn"`;
     `"simple_approach"` → `"approach"`; `"simple_intersection"` →
     `"intersection"`.
  3. `def geh_report(obs_counts, sim_pairs: dict, level, eval_s,
     covered_seconds) -> dict`:
     - Observed values are rescaled to the eval window:
       `obs_eval = obs_total * eval_s / covered_seconds`.
     - `level="turn"`: pairs are `(approach, turn)` (full format only).
     - `level="approach"`: aggregate sim pairs by approach; observed per
       approach.
     - `level="intersection"`: a single comparison of totals.
     - Comment WHY: per-turn GEH against assumed splits would only
       validate the assumption itself — granularity follows the data.
     - Status: ≥ 85% of compared values with GEH < 5 → `"matches"`; values
       exist but below → `"does_not_match"`; none → `"no_data"`. Report
       `pct_under_5`, `level`, and every pair with its values.
  4. Tests: `geh(100, 100) == 0`; `abs(geh(100, 80) - 2.108) < 0.01`
     (show the arithmetic); `geh(0, 0) == 0`; level mapping; a
     `"turn"`-level report (7 pairs, 6 under 5 → `matches` at 85.7%; 4 of 5
     → `does_not_match`; empty → no_data); an `"approach"`-level report
     aggregating sim pairs; an `"intersection"`-level single-pair report.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_geh.py -q`
- **Expected:** `9+ passed`.
- **Do NOT touch:** `evaluate.py`.

---

### Task 2.13 — Optimizer orchestration + headless CLI

- **Goal:** per period: before vs candidates → best plan, before/after
  metrics with variance, GEH at the right level, assumptions carried into
  every result — all from one command, for BOTH data formats.
- **Files:** `backend/app/optimize/optimizer.py`,
  `scripts/optimize_headless.py`,
  `backend/tests/fixtures/make_counts_full.py` (generator) +
  `backend/tests/fixtures/counts_full.csv` (committed output),
  `backend/tests/test_optimizer.py`.
- **Steps:**
  1. Fixture generator `make_counts_full.py`: writes `counts_full.csv`
     (full format) from `demand_sample.csv` replicated into 8 one-hour
     bins — 07 & 08 (AM, ×1.0), 12 & 13 (midday, ×0.6), 17 & 18 (PM, ×1.2),
     22 & 23 (night, ×0.2) — counts as `int(round(base * factor))`.
  2. `def optimize_period(net_path, plain_prefix, junction_id, rows,
     period, cfg, cache, runner=None, demand_format="full",
     assumptions: list = [], fixed_cycle_s: int | None = None) -> dict`:
     - Rows assigned to the period (2.2 rules); `no_data` → return
       `{"status": "no_data", "message": "no counts for period … — provide
       data (AGENTS §7: do not invent demand)"}`.
     - Build period flows (2.4) once; evaluate `before` (2.9) across
       `cfg.SEEDS`; Webster plan (2.6, passing `fixed_cycle_s`; on
       `WebsterUnsatError` clamp to `MAX_CYCLE_S`, flag `saturated`);
       candidates (2.7 — the cycle stays fixed when operator-set); evaluate
       each across seeds with the cache; pick the **lowest mean score**.
     - Assemble: `before`, `after`, `plan`, `candidates_top10`, `weights`,
       `seeds`, `wall_time_s`, `cache_hits`,
       `cycle_source: plan.cycle_source` (`"operator"` when a cycle was
       fixed for this period),
       `validation: geh_report(..., level=geh_level(demand_format))`,
       `demand_basis: "observed (full)"` if format=="full" else
       `"observed totals + assumed splits"`, and `assumptions` (the list
       from the upload/2.3 expansion — carried verbatim).
     - Sanity: if `after.score_mean > before.score_mean`, add
       `"warning": "no candidate improved on the before scenario — inspect
       demand, caps, and the network"` (never hide it, never fake it).
  3. `scripts/optimize_headless.py` — args `--osm` (default fixture),
     `--csv` (default `counts_full.csv`), `--period all|<id>`, `--out`,
     `--seeds` (default all `cfg.SEEDS`), `--ph-mix` (flag: pass
     `assume_ph_mix=True` to the expansion), `--cycle N` (optional
     operator-set cycle, e.g. `--cycle 180`: passed to every period's
     Webster split; the plan line marks it `operator-set`). Pipeline:
     parse CSV →
     `junction_approaches` for available labels → `expand_counts` (full
     data passes through unchanged) → per requested complete period:
     `optimize_period`. Prints per period: window, demand basis + each
     assumption line, before/after `avg_delay_s / avg_queue_veh /
     throughput_vph` with score ± std, chosen plan line
     (`NS 29s / EW 14s / cycle 51s`, with ` (operator-set)` appended when
     the cycle was fixed), GEH status **and its level**,
     warnings; writes `results.json` into `--out`.
  4. Unit test with a fake runner: `optimize_period` picks the lowest-score
     candidate, includes `weights` + `assumptions` + `demand_basis` in the
     output, and returns `no_data` for a period with no rows.
- **Verify (four runs, record all):**
  ```
  .venv\Scripts\python.exe scripts\optimize_headless.py --osm backend\tests\fixtures\crossing.osm.xml --csv backend\tests\fixtures\counts_full.csv --out data\tmp\opt1
  .venv\Scripts\python.exe scripts\optimize_headless.py --osm backend\tests\fixtures\crossing.osm.xml --csv backend\tests\fixtures\demand_simple_approach.csv --out data\tmp\opt2
  .venv\Scripts\python.exe scripts\optimize_headless.py --osm backend\tests\fixtures\crossing.osm.xml --csv backend\tests\fixtures\demand_simple_approach.csv --cycle 180 --out data\tmp\opt3
  .venv\Scripts\python.exe -m pytest backend\tests -q
  ```
- **Expected:** run 1: full-format evidence (all 4 periods, real
  before/after numbers, `demand_basis: observed (full)`, `assumptions: []`).
  Run 2: simple-format path — prints `Demand basis: observed totals +
  assumed splits` plus the turn-split/class assumption lines; only AM and
  PM are complete (the fixture has 07 and 17 bins) and the other periods
  print the no_data refusal message; GEH level is `approach`.
  Run 3: operator cycle — every chosen plan has cycle exactly 180 s with
  `cycle_source: "operator"`, greens split within it, plan line says
  `operator-set`; **record the AM-peak greens** in the commit message.
  Full suite green.
- **Do NOT touch:** `api/`, anything Phase-3.

---

### Task 2.14 — Human-executable plan text

- **Goal:** the AGENTS §9 plan formats, generated from results, printable,
  with assumptions visible whenever simple data was used.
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
     When `plan.cycle_source == "operator"` the cycle line reads
     `Cycle: {cycle} seconds (operator-set — split by demand) +
     {YELLOW+ALL_RED} seconds clearance per change` — the operator chose
     the cycle and the tool only split it, and the reader must see that.
  3. `def signalized_plan_text(period_result) -> str` — same numbers framed
     as signal timing (`Phase 1: Green to North-South {g}s (+{yellow}s
     yellow, {all_red}s all-red)` …), with the same `operator-set`
     cycle-line marker when `cycle_source == "operator"`.
  4. Both end with:
     `Source: microsimulation (SUMO) — simulated estimate, not a field
     measurement.` and `Validation: {GEH status} at {level} level
     ({pct_under_5:.0f}% of values GEH<5)` and `Objective: min
     w1*avg_delay + w2*avg_queue - w3*throughput, weights {w1,w2,w3}`
     (AGENTS §9: objective stored with every result; §10: validation
     visible).
  5. `def assumptions_text(assumptions: list) -> str` — ONLY emitted when
     the list is non-empty; one `Demand basis: observed totals + assumed
     splits (assumed values are editable in the demand page):` line plus
     one line per assumption (`- {kind}: {detail}`). Generated from the
     list — no hardcoded wording of specific values.
  6. `def plans_payload(optimize_result, project_name) -> dict` —
     `{plans: [{period_id, period_label, window, kind, plan, text, before,
     after, improvement, validation, demand_basis, assumptions, …}]}` —
     field names identical to `docs/api.md` `PlanOutput`.
  7. Tests: with a canned `period_result` (written literally in the test):
     enforcer text contains `Hold North-South traffic 29 seconds (left
     turns allowed)`, `Cycle: 51 seconds + 4 seconds clearance per change`,
     `(simulated)`; signalized text contains `Green to North-South`; a
     canned result with `cycle_source="operator"` and cycle 180 produces
     `Cycle: 180 seconds (operator-set — split by demand)`; both contain
     `simulated estimate` and the GEH line **with the level**; a result
     WITH assumptions produces the `Demand basis` + at least one
     `- kind: detail` line; a result WITHOUT assumptions produces NO
     demand-basis line; `plans_payload` keys match `PlanOutput`.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_plans.py -q`
- **Expected:** `6+ passed`.
- **Do NOT touch:** `optimizer.py` internals.

---

## Phase 2 is done when

- The strict validator rejects every malformed case in BOTH schemas.
- `scripts/optimize_headless.py` runs the committed fixture end-to-end and
  prints before/after per period with variance across ≥ 3 seeds.
- **Simple-format counts work end to end**: `demand_simple_approach.csv`
  optimizes with the demand basis + every assumption printed, and
  intersection-level `demand_simple.csv` produces the `approach_split`
  assumption too.
- GEH is computed at the data's own level and shown with that level;
  `no_data` periods are refused, not filled.
- An operator-set cycle time (e.g. `--cycle 180`) is honored exactly: every
  candidate keeps that cycle, greens are split by demand, and the plan text
  says `operator-set`.
- An unsignalized variant of the fixture yields an enforcer plan in the
  exact AGENTS §9 format (test by flipping the junction type with
  `set_junction_type` in a scratch run and recording the output).
- Every result stores its weights, objective, `demand_basis`, and
  `assumptions`; the cache demonstrably prevents a second identical run
  (run the CLI twice, compare `cache_hits`).
- The full pytest suite is green.
