# Phase 1 — Headless SUMO core

> Prerequisite: none (first phase). Read `AGENTS.md` fully before starting.
>
> **Execution rules for every task in this file:**
> - Work from the repo root: `C:\Users\rohb\Desktop\andar-simulator`.
> - All commands use the venv from Task 1.1 explicitly:
>   `.venv\Scripts\python.exe ...` (no activation needed).
> - When Python opens or writes a file, always pass `encoding="utf-8"`.
> - When Python runs a subprocess, always pass `text=True,
>   encoding="utf-8", errors="replace"`.
> - Never call `sumo` / `netconvert` by bare name in code — resolve them via
>   `app.sim.binaries` (Task 1.1). Only the Verify commands may use
>   `& "$env:SUMO_HOME\bin\netconvert.exe"`.
> - Every file in `scripts/` begins with this bootstrap (scripts run from the
>   repo root, so `backend/` must be added to `sys.path` before `app.*`
>   imports):
>   ```python
>   import sys
>   from pathlib import Path
>   sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
>   ```
> - Execute tasks **in order**. Do not start a task until the previous task's
>   Verify passes. If a Verify fails twice, stop and ask the human with the
>   exact command and output.
> - After each task: `git add -A; git commit -m "phase1: task <ID> <name>"`.
> - Never touch: `AGENTS.md`, `docs/`, `frontend/`, or files a task does not list.

---

### Task 1.1 — Environment check, venv, package skeleton, config

- **Goal:** prove SUMO + Python work; create the backend skeleton and the ONE
  config module that owns all numbers.
- **Files to create:**
  `.gitignore`, `backend/requirements.txt`, `backend/app/__init__.py`,
  `backend/app/config.py`, `backend/app/sim/__init__.py`,
  `backend/app/sim/binaries.py`, `backend/app/demand/__init__.py`,
  `backend/app/optimize/__init__.py`, `backend/app/plans/__init__.py`,
  `backend/app/models/__init__.py`, `backend/app/api/__init__.py`,
  `backend/tests/conftest.py`, `backend/tests/test_binaries.py`,
  `scripts/check_env.py`
- **Steps:**
  1. Confirm SUMO exists: in PowerShell run
     `Test-Path "$env:SUMO_HOME\bin\sumo.exe"` → must be True (it is
     `C:\Program Files (x86)\Eclipse\Sumo`). If False: **STOP** and tell the
     human (AGENTS §3).
  2. `python -m venv .venv` (system Python 3.14 is fine; if pip steps below
     fail, install Python 3.12, recreate the venv, and note it).
  3. `.venv\Scripts\python.exe -m pip install sumolib traci pytest fastapi
     "uvicorn[standard]" pydantic python-multipart`
     (`python-multipart` is included now because Phase 3 needs file uploads —
     one requirements file, no later churn.)
     Then write the pin file with Python (never PowerShell `>` — it may emit
     UTF-16, which breaks `pip install -r` later):
     ```
     .venv\Scripts\python.exe -c "import sys,subprocess; out=subprocess.run([sys.executable,'-m','pip','freeze'],capture_output=True,text=True).stdout; open('backend/requirements.txt','w',encoding='utf-8',newline='\n').write(out)"
     ```
  4. Create all `__init__.py` files listed above (empty).
  5. `backend/app/sim/binaries.py`:
     - `def find_binary(name: str) -> str:` — try `shutil.which(name)` first;
       then `Path(os.environ["SUMO_HOME"]) / "bin" / (name + (".exe" if
       os.name == "nt" else ""))`; raise `RuntimeError` listing both attempts.
     - `def sumo_version() -> str:` — run `find_binary("sumo") --version`,
       return the first line of stdout.
  6. `backend/app/config.py` — module-level constants, each with a one-line
     comment; **no other module may define numeric constants**:
     - `REPO_ROOT = Path(__file__).resolve().parents[2]`,
       `DATA_DIR = REPO_ROOT / "data"`, `PROJECTS_DIR`, `DEMO_DIR`, `TMP_DIR =
       DATA_DIR / "tmp"` (mkdir `DATA_DIR`/`TMP_DIR` lazily via a `ensure_dirs()`
       function).
     - `SEEDS = [3, 7, 11]`  # fixed seeds, reproducibility (AGENTS §7)
     - `WARMUP_S = 300`, `EVAL_S = 1800`  # warm-up + capped eval slice (AGENTS §11)
     - `YELLOW_S = 3.0`, `ALL_RED_S = 1.0`, `MIN_GREEN_S = 7`,
       `MIN_CYCLE_S = 45`, `MAX_CYCLE_S = 240`  # GUESS — 240 admits operator-set cycles (e.g. 180 s, OPEN_QUESTIONS #12); was 120 until 2026-12-07 — see docs/assumptions.md
     - `SCORE_WEIGHTS = {"w1": 1.0, "w2": 1.0, "w3": 0.05}`  # GUESS — needs
       human confirmation (AGENTS §9 / docs/OPEN_QUESTIONS.md #1)
     - `EFFECTIVE_VEHICLE_LENGTH_M = 7.0`  # GUESS — queue meters → vehicles
     - `NETCONVERT_BASE_OPTS = ["--geometry.remove", "--junctions.join",
       "--tls.discard-simple", "--tls.join", "--no-turnarounds"]`  # documented
       in docs/assumptions.md
  7. `scripts/check_env.py`: print Python version, `find_binary("sumo")`,
     `sumo_version()`, and `sumolib.__version__` if available; `sys.exit(1)`
     with a clear message on any failure. Make it importable as a module
     (`def main() -> int`).
  8. `.gitignore`:
     ```
     .venv/
     __pycache__/
     *.pyc
     .env
     data/
     !data/demo/
     node_modules/
     dist/
     ```
  9. `backend/tests/conftest.py`: `import sys; sys.path.insert(0, str(Path(
     __file__).resolve().parents[1]))` so `app` imports work from any cwd.
  10. `backend/tests/test_binaries.py`: test that `find_binary("sumo")`
      runs `--version` successfully (subprocess returncode 0).
- **Verify:**
  ```
  .venv\Scripts\python.exe scripts\check_env.py
  .venv\Scripts\python.exe -m pytest backend\tests -q
  ```
- **Expected:** check_env prints Python ≥ 3.11, a sumo.exe path, and a SUMO
  version ≥ 1.19 (**write the exact version into your commit message**);
  pytest reports `1 passed`.
- **Do NOT touch:** anything else in the repo.

---

### Task 1.2 — Fixture intersection (generated OSM XML)

- **Goal:** a committed, tiny, deterministic 4-way intersection used by every
  test — no network access ever needed in tests.
- **Files to create:** `backend/tests/fixtures/make_crossing_fixture.py`
  (generator), `backend/tests/fixtures/crossing.osm.xml` (generated, committed).
- **Steps:**
  1. The generator writes an OSM XML with `xml.etree.ElementTree`:
     - Junction node `j1` at lat `14.40930`, lon `121.04750` (Muntinlupa area).
     - Arm-end nodes: `n1` (north, lat +0.0018), `n3` (south, lat −0.0018),
       `n2` (east, lon +0.00205), `n4` (west, lon −0.00205); each with the
       junction's lon/lat for the other coordinate. (~200 m arms.)
     - Four ways, each `<way>` with `<nd ref="nX"/><nd ref="j1"/>` and tags
       `highway=residential`, `name=North Arm|East Arm|South Arm|West Arm`.
       No `oneway` tag (two-way). No `lanes` tag (netconvert default applies).
     - Root `<osm version="0.6" generator="andar-fixture">`.
  2. Run the generator; commit both files.
  3. Build a net once to observe reality:
     `& "$env:SUMO_HOME\bin\netconvert.exe" --osm-files backend\tests\fixtures\crossing.osm.xml -o data\tmp\crossing.net.xml`
- **Verify:** the netconvert command exits 0 and creates
  `data\tmp\crossing.net.xml`; netconvert stderr contains no line starting with
  `Error`.
- **Expected:** the network has roughly 8 edges (one per direction) and junction
  `j1` (possibly renamed, e.g. joined/`cluster`). **Record in the commit
  message:** the exact edge count, the junction id, and the junction type
  (`traffic_light` or `priority`) — later tasks rely on what you record.
- **Do NOT touch:** `backend/app/**`.

---

### Task 1.3 — Network build module (`netconvert` wrapper)

- **Goal:** import + rebuild functions used everywhere later, with plain-XML
  output (the editable base) and clean error reporting.
- **Files:** `backend/app/sim/build_net.py`, `backend/tests/test_build_net.py`.
- **Steps:**
  1. `class SumoError(Exception)` carrying `stderr_tail`.
  2. `def run_netconvert(args: list[str]) -> subprocess.CompletedProcess`:
     build `[find_binary("netconvert"), *args]`; run with
     `capture_output=True, text=True, encoding="utf-8", errors="replace"`;
     raise `SumoError(returncode, stderr[-2000:])` on nonzero exit.
  3. `def build_from_osm(osm_path: Path, net_dir: Path, plain_prefix: Path) ->
     Path`: runs
     `--osm-files <osm> --plain-output-prefix <plain_prefix> -o <net_dir>/net.net.xml`
     plus `config.NETCONVERT_BASE_OPTS`; creates parent dirs; returns net path.
     Plain files appear as `<prefix>.nod.xml`, `.edg.xml`, `.con.xml`,
     `.tll.xml`, `.typ.xml`.
  4. `def rebuild_from_plain(plain_prefix: Path, out_net: Path) -> None`: runs
     `netconvert -n <p>.nod.xml -e <p>.edg.xml -x <p>.con.xml -i <p>.tll.xml
     -t <p>.typ.xml -o <out_net>` (skip `-i`/`-x` if those files do not exist).
  5. Tests (`test_build_net.py`, use `pytest`'s `tmp_path`): build the fixture
     into `tmp_path`; assert net file exists and parses with ElementTree; assert
     the 5 plain files exist; count `<edge>` elements with a shape (record what
     you saw in Task 1.2 — assert that exact number now); run the build a second
     time into the same dir (idempotent overwrite, no exception).
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_build_net.py -q`
- **Expected:** `3 passed` (or 4 if you split asserts). No netconvert `Error`
  lines during the test run.
- **Do NOT touch:** `binaries.py`, tests from earlier tasks.

---

### Task 1.4 — Vehicle types (the 8 classes, ONE config file)

- **Goal:** all vehicle parameters live in exactly one place; a writer produces
  `vtypes.add.xml`; permission-safe vClass choices are documented.
- **Files:** `backend/app/vehicle_params.py`, `backend/app/sim/vtypes.py`,
  `backend/tests/test_vtypes.py`.
- **Steps:**
  1. `backend/app/vehicle_params.py` — a dict `VEHICLE_TYPES` keyed by class id
     with fields `vClass, length, width, accel, decel, maxSpeed, minGap`.
     Use these values, each on its own line with the trailing comment kept:

     | id | vClass | length×width | accel | decel | maxSpeed | minGap |
     |---|---|---|---|---|---|---|
     | car | passenger | 4.5×1.8 | 2.6 | 4.5 | 16.67 | 2.5 |
     | suv | passenger | 4.8×1.9 | 2.6 | 4.5 | 16.67 | 2.5 |
     | jeepney | passenger | 7.5×2.0 | 1.3 | 4.5 | 13.89 | 2.5 |
     | bus | bus | 12.0×2.5 | 1.0 | 4.5 | 13.89 | 2.5 |
     | truck | truck | 8.0×2.4 | 1.3 | 4.5 | 13.89 | 2.5 |
     | motorcycle | motorcycle | 2.1×0.8 | 4.0 | 4.5 | 16.67 | 1.5 |
     | tricycle | moped | 2.6×1.2 | 1.8 | 4.5 | 8.33 | 1.5 |
     | ebike | moped | 2.0×0.8 | 1.5 | 4.5 | 6.94 | 1.5 |

     `# GUESS` on every row (dims are from AGENTS §6, also GUESS; accel/speeds
     are new guesses). Two `# DECISION` comments: jeepney → `passenger`
     (permission-safe; AGENTS allowed "bus or passenger"); tricycle/ebike →
     `moped` with a note: "Task 1.9 checks permissions; if banned on any
     approach, remap to `passenger` and report."
  2. `backend/app/sim/vtypes.py`:
     `def write_vtypes(out_path: Path, remaps: dict[str, str] = {}) -> Path` —
     writes `<additional>` with one `<vType id=... vClass=... length=...
     width=... accel=... decel=... maxSpeed=... minGap=.../>` per class
     (`remaps` replaces the vClass value for that id). UTF-8.
  3. Tests: write to `tmp_path`; parse the XML; assert exactly the 8 ids
     `car, suv, jeepney, bus, truck, motorcycle, tricycle, ebike`; assert a
     remap `{"ebike": "passenger"}` changes only ebike's `vClass`.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_vtypes.py -q`
- **Expected:** `2 passed`.
- **Do NOT touch:** `build_net.py`, `config.py` values.

---

### Task 1.5 — Network inspection: approaches, compass labels, turn classification

- **Goal:** name every approach (N/E/S/W), classify every connection L/T/R,
  list all (approach, turn, exit) pairs.
- **Files:** `backend/app/sim/network.py`, `backend/tests/test_network.py`,
  extend `backend/tests/conftest.py` with a session fixture `fixture_net` that
  builds the fixture net into a `tmp_path_factory` dir once.
- **Steps:**
  1. `def load_net(net_path) -> sumolib.net.Net`:
     `sumolib.net.readNet(str(net_path), withConnections=True, withPrograms=True)`.
  2. `def junction_approaches(net, junction_id) -> list[Approach]` — incoming
     edges of the junction node (`node.getIncoming()`); each `Approach` has
     `edge_id`, `lane_count` (`edge.getLaneNumber()`), and `label`.
  3. `def approach_label(edge) -> str` — compass label = the side traffic
     comes **from**, i.e. opposite of travel bearing. Travel bearing = bearing
     of the edge's last shape segment (pointing into the junction), computed
     with `math.degrees(math.atan2(dx, dy))` (north=0, clockwise). Label rules:
     bearing in `(157.5, 202.5]` → `"N"`; `(67.5, 112.5]` → `"W"`;
     `(247.5, 292.5]` → `"E"`; `(337.5, 360]∪[0, 22.5]` → `"S"`. If two
     approaches would share a label, append the edge id in brackets to keep
     labels unique (record it; the fixture will not hit this).
  4. `def classify_turn(net, from_edge, to_edge) -> str` — signed angle between
     the from-edge's inbound direction and the to-edge's outbound direction
     (first shape segment away from junction). `abs < 45°` → `"T"`;
     `45..135` with positive cross-product (z > 0 in x-east/y-north coords) →
     `"L"`, negative → `"R"`; `> 135°` → raise `UTurnNotSupported`.
  5. `def turn_pairs(net, junction_id) -> list[TurnPair]` — for every
     connection at the junction (`net.getNode(jid)` → its connections; or
     iterate `net.getEdges()` incoming and each edge's `getOutgoing()`):
     `(from_edge_id, turn, to_edge_id, from_label, to_label)` with the exit
     label = compass of the exit edge itself.
  6. Tests: on `fixture_net`, assert exactly 4 approach labels `{N, E, S, W}`;
     exactly 12 turn pairs; each approach has one L, one T, one R;
     `classify_turn` of `N→E` is `"L"`, `N→W` is `"R"`, `N→S` is `"T"`
     (north-approach traffic travels south: east exit = left).
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_network.py -q`
- **Expected:** all pass (≈6 tests). If the junction id from Task 1.2 was
  renamed (e.g. `cluster_...`), use the recorded id in the fixture.
- **Do NOT touch:** `build_net.py`, `vtypes.py`.

---

### Task 1.6 — Demand CSV → flows with embedded routes

- **Goal:** turn count rows into a SUMO routes file where every flow follows
  the exact counted (approach → turn → exit) path. Full validation is Phase 2;
  here the loader only needs well-formed rows.
- **Files:** `backend/app/demand/flows.py`,
  `backend/tests/fixtures/demand_sample.csv`, `backend/tests/test_flows.py`.
- **Steps:**
  1. Create `backend/tests/fixtures/demand_sample.csv` with EXACTLY this
     content (16 data rows; single time bin; moderate volumes — safe on a
     1-lane approach):
     ```
     intersection_id,approach,turn,time_start,time_end,vehicle_class,count
     fixture-crossing,N,T,07:00,08:00,car,150
     fixture-crossing,N,T,07:00,08:00,motorcycle,50
     fixture-crossing,N,L,07:00,08:00,car,50
     fixture-crossing,N,R,07:00,08:00,car,50
     fixture-crossing,E,T,07:00,08:00,car,100
     fixture-crossing,E,T,07:00,08:00,motorcycle,30
     fixture-crossing,E,L,07:00,08:00,car,20
     fixture-crossing,E,R,07:00,08:00,car,30
     fixture-crossing,S,T,07:00,08:00,car,100
     fixture-crossing,S,T,07:00,08:00,motorcycle,30
     fixture-crossing,S,L,07:00,08:00,car,20
     fixture-crossing,S,R,07:00,08:00,car,30
     fixture-crossing,W,T,07:00,08:00,car,100
     fixture-crossing,W,T,07:00,08:00,motorcycle,30
     fixture-crossing,W,L,07:00,08:00,car,20
     fixture-crossing,W,R,07:00,08:00,car,30
     ```
  2. `backend/app/demand/flows.py`:
     - `def load_rows_naive(csv_path) -> list[dict]` — `csv.DictReader`;
       convert `count` to `int`, `time_start/end` `"HH:MM"` → seconds-since-
       midnight. (Real validation arrives in Phase 2 Task 2.1.)
     - `class FlowBuildError(Exception)` with a `.message` naming the problem
       and the valid options.
     - `def build_flows(net, junction_id, rows, out_path, begin_s=0,
       end_s=3600) -> Path`:
       - Group rows by `(approach, turn, vehicle_class)`; rate_vph =
         `count * 3600 / (time_end - time_start)`; `number = round(rate_vph *
         (end_s - begin_s) / 3600)`.
       - Map approach label → edge via Task 1.5; find the exit edge for the
         turn via `turn_pairs`. Unknown approach or unmapped turn →
         `FlowBuildError` listing the valid labels/pairs.
       - Write `<routes>` containing, per group:
         `<flow id="f_{approach}_{turn}_{class}" type="{class}" begin="{begin_s}"
         end="{end_s}" number="{number}"><route edges="{in_edge} {out_edge}"
         /></flow>`.
  3. Tests: build flows on `fixture_net` from `demand_sample.csv`; parse the
     XML; assert 16 `<flow>` elements, unique ids, every `route/@edges` pair
     exists in `turn_pairs`, every `type` is one of the 8 class ids; a row with
     approach `X` raises `FlowBuildError` whose message contains `N, E, S, W`.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_flows.py -q`
- **Expected:** `3 passed`.
- **Do NOT touch:** `app/sim/run.py` (next task), Phase-2 validation code.

---

### Task 1.7 — Headless simulation runner

- **Goal:** run `sumo` deterministically, capture all outputs and warning
  counts; prove the fixture simulates cleanly.
- **Files:** `backend/app/sim/run.py`, `backend/tests/test_run_sim.py`.
- **Steps:**
  1. `class SimOutput` (dataclass): `paths: dict[str, Path]`,
     `returncode: int`, `teleports: int`, `collisions: int`,
     `stderr_tail: str`.
  2. `class SimRunner` with `def run(self, net_path, routes_path,
     additional_paths: list[Path], out_dir: Path, seed: int, begin_s: int,
     end_s: int) -> SimOutput`:
     - Command:
       `sumo --net-file <net> --route-files <routes> --additional-files <comma-
       joined> --begin <begin_s> --end <end_s> --seed <seed> --step-length 1
       --tripinfo-output <out>/tripinfo.xml --queue-output <out>/queue.xml
       --vehroute-output <out>/vehroute.xml --statistic-output <out>/stats.xml
       --time-to-teleport 300 --collision.action warn --collision.check-junctions
       --no-step-log --duration-log.statistics`
     - Run with `capture_output=True, text=True, encoding="utf-8",
       errors="replace"`; nonzero exit → raise `SimRunError` with the stderr
       tail (this becomes API error `SUMO_FAILED` later).
     - Count `teleports` = stderr lines containing `Teleporting vehicle`;
       `collisions` = stderr lines containing `collision`.
  3. Integration test (`fixture_net` + vtypes + flows from 1.6, `out_dir` under
     `tmp_path`): run `seed=3, begin=0, end=600`. Assert: returncode 0; all
     four output files exist; `tripinfo.xml` contains **more than 50**
     `<tripinfo>` elements (840 vph × 10 min ≈ 140 vehicles) and fewer than
     250; `teleports == 0` and `collisions == 0`.
     **If teleports/collisions are consistently > 0:** reduce every count in
     `demand_sample.csv` by 30% and say so in the commit message. Never delete
     the assertion (AGENTS §13).
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_run_sim.py -q`
- **Expected:** `1 passed` in well under a minute; **record the exact
  tripinfo count** in the commit message.
- **Do NOT touch:** `metrics.py` (next task), the runner's flag list beyond
  what is specified.

---

### Task 1.8 — Output parsers → metrics (delay, queue, throughput per approach)

- **Goal:** turn the four SUMO output files into one metrics dict, per approach.
- **Files:** `backend/app/sim/metrics.py`, `backend/tests/test_metrics.py`.
- **Steps:**
  1. **Inspect first:** open the files the Task 1.7 test just wrote
     (`tmp_path` is ephemeral, so re-run a sim from a Python shell or a scratch
     script into `data\tmp\inspect`). Record the attribute names you actually
     see. **Verified on SUMO 1.26.0 (Task 1.7):** `tripinfo` has `id, depart,
     duration, waitingTime, timeLoss`; `vehroute` `<vehicle>` has `id, depart`
     and a `route/@edges` child; `queue` is `<queue-export><data
     timestep=".."><lanes><lane id=".." queueing_length=".."
     queueing_length_experimental=".." queueing_time=".."/></lanes></data>…`
     (one `data` element per timestep — the timestep is an ATTRIBUTE, lanes
     sit in a `lanes` container); `stats.xml` has `<vehicles loaded=..
     inserted=.. running=.. waiting=../>` etc. If anything differs from this
     list on the installed SUMO, adapt the parser to reality and note it in a
     code comment.
  2. Pure functions (ElementTree), each with a tiny unit test using inline
     XML strings:
     - `parse_tripinfo(path, warmup_s)` → `n_completed`, `avg_timeLoss_s`,
       `avg_wait_s` over vehicles with `depart >= warmup_s`.
     - `parse_vehroute(path, warmup_s)` → `{(first_edge, last_edge): count}`
       over vehicles with `depart >= warmup_s`.
     - `parse_queue(path, warmup_s, effective_len_m)` → per timestep, per lane
       `queueing_length / effective_len_m` vehicles; aggregate **per edge**
       (lane id before the last `_`); return `mean` and `max` per edge.
     - `parse_stats(path)` → inserted, running, teleports, collisions,
       meanWaitingTime (cross-check fields).
  3. `def summarize(net_path, junction_id, out_paths, warmup_s, eval_s,
     end_s) -> dict` — join tripinfo ↔ vehroute by vehicle `id` to attribute
     delay per (approach,turn) and per approach (first edge → approach label
     via Task 1.5); build:
     `avg_delay_s, avg_delay_per_approach, avg_queue_veh (mean over approaches),
     max_queue_veh, queue_per_approach, throughput_vph = n_completed * 3600 /
     eval_s, inserted, completed, teleports, collisions`.
  4. Unit tests: hand-written mini XMLs with known numbers (give two tripinfo
     rows, assert the mean); GEH-style math is Phase 2 — nothing here.
  5. Integration test: extend the Task 1.7 test — call `summarize` and assert
     `0 < avg_delay_s < 120`, `400 < throughput_vph < 1200`, every approach key
     present in `avg_delay_per_approach`.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_metrics.py
  backend\tests\test_run_sim.py -q`
- **Expected:** all pass; **record the fixture's real avg_delay_s and
  throughput_vph** in the commit message.
- **Do NOT touch:** `run.py`.

---

### Task 1.9 — vClass permission check (+ reported fallback)

- **Goal:** guarantee every defined class can actually drive the intersection
  (AGENTS §6 "Check road permissions"), with a non-silent fallback.
- **Files:** `backend/app/sim/permissions.py`,
  `backend/tests/test_permissions.py`.
- **Steps:**
  1. `def check_permissions(net_path, junction_id) -> dict` — for every class
     in `VEHICLE_TYPES` (after remaps — none yet), for every approach edge and
     every exit edge at the junction: `lane.allows(vClass)` via sumolib for
     each lane. Collect `banned[class_id] = [edge_ids...]`.
  2. `def fallback_remaps(banned: dict) -> dict` — for `tricycle`/`ebike`
     banned anywhere → `{"tricycle": "passenger"}` / `{"ebike": "passenger"}`
     (DECISION from Task 1.4). Any OTHER class banned → return `{}` and a
     `warnings` list instead (that is a stop-and-ask case, not an auto-fix).
  3. Test on `fixture_net`: the report covers all 8 classes; record what is
     actually banned on the fixture in a comment; if mopeds are banned, assert
     `fallback_remaps` returns the remap and `write_vtypes(remaps=...)`
     produces `vClass="passenger"` for those classes.
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_permissions.py -q`
- **Expected:** pass; the commit message states for each of the 8 classes
  whether it is allowed on all fixture edges (e.g. "moped banned on 0/8 edges"
  or the real numbers).
- **Do NOT touch:** the parameter values in `vehicle_params.py`.

---

### Task 1.10 — End-to-end headless CLI + README

- **Goal:** one command: OSM + CSV in → per-approach metrics out, with sanity
  checks and visible warnings; README quickstart exists (AGENTS §13).
- **Files:** `scripts/run_headless.py`, `README.md`.
- **Steps:**
  1. `scripts/run_headless.py` — args: `--osm PATH` (default the fixture),
     `--csv PATH` (default the sample), `--junction ID` (default: auto-pick the
     junction with the most incoming edges; print the picked id), `--seconds`
     (default 600), `--seed` (default `config.SEEDS[0]`), `--out` (default
     `data\tmp\run1`).
     Pipeline (reusing ONLY Phase-1 modules): permission check → vtypes (with
     `fallback_remaps`, printing `REMAP: tricycle -> passenger` if applied) →
     build net + plain → naive CSV load → flows → run (begin 0, end
     `--seconds`; metrics filtered with `warmup_s=0` here — warm-up applies to
     Period-2 flows) → `summarize` → write `metrics.json` + `run_report.txt`
     into `--out` → print a compact JSON summary.
  2. Sanity checks in the CLI: `completed == 0` → exit 1 with "vehicles never
     exited — investigate"; `teleports > 0` or `collisions > 0` → print
     `WARNING: N teleports, M collisions — investigate (AGENTS §13)` but
     still exit 0; `inserted - completed > 15% of inserted` → print
     "possible gridlock / demand too high".
  3. Create `README.md` at the repo root (it does not exist yet):
     - Title: `ANDAR Simulator` — one paragraph: web-based SUMO simulator and
       per-period scheme recommender for Philippine intersections; results are
       **simulated estimates**.
     - Prerequisites: SUMO installed with `SUMO_HOME` set; Python 3.11+.
     - Setup: venv + `pip install -r backend/requirements.txt` +
       `python scripts/check_env.py`.
     - Quick demo (the Verify command below).
     - Pointers to `docs/` (plan, API, assumptions, open questions).
     - A `## Deployment` placeholder section saying it is filled in Phase 5.
- **Verify:**
  ```
  .venv\Scripts\python.exe scripts\run_headless.py --osm backend\tests\fixtures\crossing.osm.xml --csv backend\tests\fixtures\demand_sample.csv --seconds 600 --out data\tmp\run1
  ```
- **Expected:** exit 0; summary shows `completed` in the 100–160 range,
  `teleports: 0, collisions: 0`, four approach keys, `data\tmp\run1\metrics.json`
  exists. Paste the printed JSON summary into the commit message. Then run the
  full suite once: `.venv\Scripts\python.exe -m pytest backend\tests -q` →
  everything passes.
- **Do NOT touch:** `AGENTS.md`, `docs/**`.

---

## Phase 1 is done when

- Every Verify above ran with real output recorded in commit messages.
- `scripts/run_headless.py` works end-to-end on the committed fixture.
- All 8 vehicle types live in ONE file; permission status of each is recorded.
- Teleports/collisions are counted everywhere and are 0 on the fixture.
- README.md exists with a working quickstart; the full pytest suite is green.
