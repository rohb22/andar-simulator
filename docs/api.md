# API Contract — ANDAR Simulator

**Source of truth for endpoints.** Update this file **before** changing any
endpoint (AGENTS §12). The backend implements exactly this; the frontend types
mirror it. The FastAPI backend serves at the URL configured by the deployer
(e.g. `http://<host>:8000`); the frontend learns it from `VITE_API_URL`.

- Transport: JSON unless stated (file uploads are `multipart/form-data`).
- Timestamps: ISO-8601 UTC strings.
- All long work (simulate, optimize) is **async**: POST returns a Job; poll
  `GET /jobs/{job_id}` until `done` or `failed`.
- No auth in v1 (free/demo deployment). Limitation documented in README.

## Error envelope

Every non-2xx response uses one shape (FastAPI exception handlers produce it),
apart from the documented row-level exceptions below:

```json
{
  "error": {
    "code": "VALIDATION",
    "message": "demand CSV row 5: count is -3",
    "details": ["CSV row 5", "count must be >= 0"]
  }
}
```

| HTTP | code | When |
|---|---|---|
| 400 | `VALIDATION` | Invalid input (CSV contents, edit ops, bad params) |
| 400 | `OVERPASS_FAILED` | All Overpass mirrors failed (use file upload instead) |
| 400 | `AREA_TOO_LARGE` | bbox > 0.5 km² — this tool is for one intersection |
| 404 | `NOT_FOUND` | Unknown project/job/result id |
| 409 | `PRECONDITION` | Project not ready (e.g. optimize before demand upload) |
| 409 | `JOB_RUNNING` | Another job is already active for this project |
| 500 | `SUMO_FAILED` | SUMO exited nonzero; `details` carries the stderr tail |
| 503 | `INTERNAL` | Unexpected backend error |

The documented exceptions are the row-level `valid`/`errors` 400 bodies of
`POST /projects/{id}/network/edits` and of a CSV parse failure on
`POST /projects/{id}/demand` (both below). Every other non-2xx response uses the
envelope above.

## Core schemas (Pydantic v2 style)

```python
class BBox(BaseModel):
    min_lon: float; min_lat: float; max_lon: float; max_lat: float

class Project(BaseModel):
    id: str                      # "p_<8hex>"
    name: str
    source: Literal["bbox", "osm_file"]
    created_at: datetime
    junction_id: str | None       # selected target junction
    status: Literal["new", "network_ready", "demand_ready"]

class EditOp(BaseModel):          # closed set of 5 (AGENTS §8)
    op: Literal["set_lane_count", "set_speed", "toggle_one_way",
                "set_turn_permission", "set_junction_type"]
    # set_lane_count:  edge_id: str, count: int (1..8)
    # set_speed:        edge_id: str, speed_kmh: float (5..100)
    # toggle_one_way:   edge_id: str
    # set_turn_permission: from_edge: str, to_edge: str, allowed: bool
    # set_junction_type: junction_id: str,
    #     jtype: Literal["traffic_light", "priority", "unregulated"]

class CsvError(BaseModel):
    code: str; row: int; message: str

class PeriodSummary(BaseModel):
    id: str; label: str; window: str         # "07:00-09:00"
    status: Literal["complete", "no_data"]
    total_vehicles: int
    covered_minutes: int
    assumed_zero: list[str]                  # labeled "assumed" in UI

class Assumption(BaseModel):                 # every inferred dimension, shown in the UI
    kind: Literal["class_all_car", "class_mix", "turn_split", "approach_split",
                  "counts_unit", "turn_split_adjusted"]
    detail: str                              # one human sentence
    editable: bool                           # true when the UI lets the user change it
    values: dict | None                      # e.g. {"T": 0.70, "R": 0.15, "L": 0.15}

class DemandSummary(BaseModel):
    valid: bool
    errors: list[CsvError]
    intersection_id: str | None
    format: Literal["full", "simple_approach", "simple_intersection"]
    classes_present: list[str]
    periods: list[PeriodSummary]
    assumptions: list[Assumption]            # empty for full-format data
    notes: list[str]                         # e.g. resolved header aliases

class Metrics(BaseModel):
    avg_delay_s: float;  avg_delay_per_approach: dict[str, float]
    avg_queue_veh: float; max_queue_veh: float
    queue_per_approach: dict[str, float]
    throughput_vph: float
    inserted: int; completed: int; teleports: int; collisions: int
    warmup_s: int; eval_s: int; seeds: list[int]
    score: float
    weights: dict[str, float]                # {"w1": .., "w2": .., "w3": ..}
    # Additive, backwards compatible, where a run produced them: `score_std`
    # (sample std of the per-seed scores) and `counts` ({"N/T": vehicles},
    # the simulated movement counts the GEH report was computed from).
    # PlanOutput.before/after carry the 15 fields above (no score_std/counts).

class GehPair(BaseModel):
    approach: str; turn: str; observed: float; simulated: float; geh: float

class GehReport(BaseModel):
    status: Literal["matches", "does_not_match", "no_data"]
    level: Literal["turn", "approach", "intersection"]  # the data's own granularity
    pct_under_5: float
    pairs: list[GehPair]                     # turn="" at coarser levels

class Phase(BaseModel):
    name: str                                # "Northbound", "X Street", "Arm 358358371#4"
    green_s: int
    left_turns: Literal["permitted"]
    movements: list[list[str]]               # [[from_edge, to_edge], ...] — all share ONE from_edge

# A phase serves exactly ONE approach (one from_edge). One approach green at a
# time means there is no opposing green movement, so its turns (including
# lefts) cannot conflict — safety by construction, and the field instruction
# stays a single unambiguous sentence: "hold northbound".

class TimingPlan(BaseModel):
    cycle_s: int; yellow_s: float; all_red_s: float
    cycle_source: Literal["webster", "operator"]  # operator = human-set cycle, we split it
    phases: list[Phase]                      # K named movement groups (K >= 1)
    min_green_s: int                         # the floor used = max(MIN_GREEN_S, min hold)
    max_cycle_s: int

class TimingConstraints(BaseModel):
    # Which bounds actually shaped the chosen plan. binding == [] means the
    # plain Webster optimum; values name the bounds that bound it.
    min_hold_s: int; max_cycle_s: int; fixed_cycle_s: int | None
    binding: list[Literal["min_hold", "max_cycle", "fixed_cycle"]]

class BaselineInfo(BaseModel):
    # What the recommended plan was compared with ("Compared with: ...").
    mode: Literal["unregulated", "imported", "entered"]
    # Finished product copy:
    #   unregulated: "unregulated junction (no signal or officer)"
    #   imported:    "signal program imported with the map (cycle 72 s, 3 phase(s))"
    #                or "junction as imported with the map (no signal or officer)"
    #   entered:     "your entered current plan (cycle 118 s — Northbound 40 s,
    #                 Eastbound 30 s, ...)"
    description: str
    cycle_s: int | None                       # null when the baseline has no cycle
    phases: list[dict]                        # [{"name": str, "green_s": int}] — entered only, else []

class Recommendation(BaseModel):
    # One verdict per period, stated before any table. The text is product
    # copy: it is returned verbatim by the UI and closes the plan text.
    kind: Literal["apply_rotation", "keep_current", "not_feasible"]
    text: str
    # apply_rotation: "Use this rotation. Expected average delay: 38 -> 24
    #   seconds (simulated)."
    # keep_current: "This rotation is slower than no control at these volumes."
    #   (the proposed rotation is still reported underneath with its numbers)
    # not_feasible: "This junction cannot be run one direction at a time at
    #   these volumes: total Y = 1.34 (Surasak Road 0.81, Sathon Road 0.53).
    #   Options: add a lane on Surasak Road or divert some traffic."
    #   (carried on a skipped period; no plan exists)

class PlanOutput(BaseModel):
    period_id: str; period_label: str; window: str
    kind: Literal["signalized", "enforcer"]
    plan: TimingPlan
    constraints: TimingConstraints | None    # additive; absent on older stored results
    baseline: BaselineInfo | None            # additive; what "current" meant
    text: str                                # human-executable plan text
    # additive: the verdict; a result stored before verdicts existed carries
    # none, and the plan text then has no closing Recommendation: line.
    recommendation: Recommendation | None
    before: Metrics; after: Metrics
    improvement: dict[str, float]            # delay_delta_s, queue_delta_veh, throughput_delta_vph
    validation: GehReport
    demand_basis: Literal["observed (full)", "observed totals + assumed splits"]
    assumptions: list[Assumption]            # carried from the demand upload
    objective: str                           # "min w1*avg_delay + w2*avg_queue - w3*throughput"
    weights: dict[str, float]
    generated_at: datetime

class Job(BaseModel):
    id: str                                  # "j_<8hex>"
    kind: Literal["simulate", "optimize"]
    project_id: str
    status: Literal["queued", "running", "done", "failed"]
    progress: int                            # 0..100
    step: str | None                         # e.g. "evaluating candidate 12/40"
    error: dict | None                       # error envelope object on failure
    result: dict | None                      # inline payload when done
    created_at: datetime; updated_at: datetime
```

## Job lifecycle

`queued` → `running` → `done | failed`.
- Created via `POST /projects/{id}/simulate` or `/optimize`; returns `202` + Job.
- `progress`: simulate = 0→100 across seeds; optimize = evaluated_candidates /
  total_candidates × 100, with `step` naming the current candidate.
- `done` → `result` inline (see endpoint schemas) and persisted under
  `data/projects/<id>/results/`.
- `failed` → `error` is the envelope; `SUMO_FAILED` carries the stderr tail.
- One active job per project; a second POST returns `409 JOB_RUNNING`.
- Backend restart: `running` jobs are marked `failed` ("interrupted by restart").

## Endpoints

### GET /health
`200 {"status": "ok", "sumo_version": "1.xx.x", "cpu_workers": 3, "profile": "field"}`

### POST /projects
Create one intersection project. Either JSON body (bbox) or multipart (file):

- JSON: `{"name": "National Ave x Tupi St", "bbox": {..BBox..}}`
  → backend fetches OSM via Overpass (free), saves raw `.osm.xml`, builds net.
- Multipart: fields `name` + `osm_file` (an `.osm`/`.osm.xml` export, XML only).

`bbox` max area 0.5 km² (`AREA_TOO_LARGE` otherwise). After network build the
backend auto-selects the junction with the most incoming edges as the target
and returns it plus alternatives.

`201` → `{"project": Project, "junction_candidates": [{"id": str, "label": str,
"incoming_edges": int, "junction_type": str}]}`
Errors: `400 VALIDATION` (bad body, blank name, missing/non-OSM upload, or no
junction with 2+ arms), `400 OVERPASS_FAILED | AREA_TOO_LARGE`,
`500 SUMO_FAILED`.

### POST /projects/{id}/junction
`{"junction_id": "..."}` → switch the target junction. `200` →
`{"project": Project}`, plus `note` when the switch cleared demand (below).
Switching to a **different** junction clears the stored demand (`counts.csv`,
`counts.json`, `upload_meta.json`, `summary.json`), because the uploaded
approach/turn labels belong to the old target junction; the project goes back to
`status: "network_ready"` and the body carries
`"note": "target junction changed — demand cleared; re-upload counts for the new junction"`.
Switching to the junction already selected is a no-op: nothing is cleared and no
`note` is returned. Errors: `404`, `400 VALIDATION`.

### GET /projects
`200` → `{"projects": [Project]}`

### GET /projects/{id}
`200` → `{"project": Project}` · `404`

### DELETE /projects/{id}
Deletes one project for good: its database row, its jobs rows, and the whole
`data/projects/<id>/` folder (osm, net, demand, runs, results). The
content-hash run cache (`data/cache.db`) is deliberately kept — it is shared
and harmless.

`204` → no body · `404 NOT_FOUND` for an unknown project ·
`409 JOB_RUNNING` when a job is queued or running for the project (wait for
it to finish, or let it fail, before deleting).

### GET /projects/{id}/intersection
The curated intersection: which junction node(s) form its centre and what each
touching edge is. Stored at `<project>/net/intersection.json`; with nothing
stored, the backend proposes the largest junction in the network as the centre
and derives default roles from edge direction, so the editor always opens with
something sensible.

`200` → `{"intersection": {"center_junctions": [ids], "edges": {edge_id:
{"name": str | null, "role": "entering" | "exiting" | "excluded"}},
"phase_order": [edge_ids]}, "arms": [{"edge": id, "name": str | null,
"role": ..., "lanes": int, "from_label": str | null}], "warnings": []}`

`arms` lists every edge touching the centre. Defaults: an edge whose
to-junction is a centre node is `entering`, one whose from-junction is
`exiting`; a two-way street therefore shows as one entering and one exiting
arm. Edges **between** centre nodes are internal and are never arms.

### POST /projects/{id}/intersection
Body `{"center_junctions": [...], "edges": {edge_id: {"name", "role"}},
"phase_order": [...]}` — full replacement (same semantics as edits). Rules:
centre junction ids must exist; edges must touch the centre; roles must be
valid; `phase_order` may list only kept entering edges.

`200` → the stored intersection + `arms` + `warnings` + `note`. When the set
of kept entering arms changed, stored demand is cleared (its approach mapping
was built for the old arms) and `note` says so — exactly like a junction
switch. `400 VALIDATION` on invalid ids/roles.

**Derived everywhere:**

- **Phases** = one per kept entering arm (single-approach rule unchanged),
  named by the arm's `name` (fallback: compass label, else `Arm <edge>`),
  ordered by `phase_order`. `GET/POST /projects/{id}/phases` remain for
  reading/overriding the derived plan.
- **Demand** `approach` values may be an arm **name** (case-insensitive), a
  compass label, or `edge:<id>`; errors list the valid arms by name.
  Excluded edges never appear in any arm list, phase, metric or plan.
- **Simulation / optimization** use only kept arms and their movements.

### GET /projects/{id}/network
Display geometry for the viewer/editor:

```json
{
  "junctions": [{"id": "...", "type": "traffic_light", "lon": .., "lat": ..}],
  "edges": [{"id": "...", "from_junction": "...", "to_junction": "...",
             "name": "North Arm", "lane_count": 1, "speed_kmh": 30.0,
             "one_way": false, "label": "N",
             "shape": [[121.0475, 14.4093], ...],
             "lanes": [{"index": 0, "speed_kmh": 30.0, "allows": ["passenger"]}]}],
  "turns": [{"from_edge": "...", "to_edge": "...", "turn": "L",
             "from_label": "N", "to_label": "E"}],
  "junction_id": "<selected>", "network_version": 2,
  "warnings": []
}
```

`warnings` carries plain-language notes the viewer shows, e.g. an approach arm
that is diagonal (bearing outside the N/E/S/W ±45° windows): it is rendered
but **unlabelled**, listed here, and any demand upload for that junction is
refused with `400 VALIDATION` carrying the same message — a diagonal arm is a
human modelling decision, never guessed.
`label` present only for edges touching the selected junction. Errors: `404`.

### GET /projects/{id}/network/edits
`200` → `{"ops": [EditOp], "network_version": int}`

### GET /projects/{id}/phases
The intersection's phase plan: one phase per kept entering arm, in order.

`200` → `{"phases": [{"id": "p1", "name": "Northbound",
  "movements": [["201", "-203"], ["201", "-204"], ...]}, ...],
  "source": "stored" | "default", "unassigned": [["from","to"], ...],
  "warnings": []}`

With no stored plan, `source: "default"` returns one phase per kept entering
arm that has at least one real movement, ordered by the curation's `phase_order`
then N, E, S, W then edge id. `name` is the arm's curated name, else its compass
label when unambiguous, else `"Arm <edge-id>"` (docs/api.md intersection
section; the human renames it in the curation canvas). The optimizer can run
before anyone edits.

### POST /projects/{id}/phases
Body `{"phases": [{"id", "name", "movements"}]}` — the FULL list (same
semantics as edits). Rules: every movement must exist at the curated centre
junction(s); **all movements in a phase must share one `from_edge`** ("a phase
serves one approach"); a movement appears in at most one phase; a phase may not
be empty; movements may deliberately be left unassigned (reported, never green).

`200` → the stored list + `warnings` (e.g. an approach with no movements).
`400 VALIDATION` on unknown movement ids (listing valid ones) or a
multi-approach phase (plain message naming the offending movement).

`POST /optimize` and `POST /simulate` use the stored phase plan when present;
otherwise the per-approach default. Constraints: each phase is held at least
the operator's minimum hold (`min_hold_s`, default `config.MIN_HOLD_S = 10 s`,
allowed 7–40 s) and the configured minimum green; clearance follows every phase
change. The minimum feasible cycle is `K × (hold + clearance)`. The
operator-set cycle (when given) is split across the phases by demand, never
changed; when it is shorter than `K × (hold + clearance)` the request is refused
(see `POST /optimize`).

### POST /projects/{id}/network/edits
Body: `{"ops": [EditOp]}` — the **full, complete** ops list (not a delta).
Semantics: base plain-XML is regenerated from OSM, all ops applied in order, net
rebuilt and validated. Sending `[]` resets to the OSM base.

`200` → `{"project": Project, "network_version": int, "valid": true,
"errors": [], "notes": []}`
`400 VALIDATION` → `{"valid": false, "errors": [{"code": "EDIT_FAILED",
"message": "edge 'x' does not exist", "details": [...]}]}` — previous valid
network and the stored ops list are kept; the rejected body is returned and the
rejected ops are not persisted. `notes` is additive: plain-language hints about
an applied edit (e.g. a mirrored one-way edge).

### POST /projects/{id}/demand
Multipart: `csv_file` (the counts CSV) + optional `approach_map`
(`{"NE": "N"}` — remap CSV approach labels to network labels; part of the
mapping-review step in AGENTS §7) + optional `turn_split` (JSON, e.g.
`{"T": 0.7, "R": 0.15, "L": 0.15}`), `assume_ph_mix` (`"true"`), and
`counts_unit` (`"vehicles"` default | `"vph"` — hourly rates converted to
vehicles per bin, labeled).

Two CSV schemas are accepted (detected by header):
- `full` (AGENTS §7): `intersection_id,approach,turn,time_start,time_end,vehicle_class,count`
- `simple_approach`: `time_start,time_end,approach,count` (+ optional `location`, informational)
- `simple_intersection`: `time_start,time_end,count`

For simple data, missing dimensions are filled by LABELED assumptions (turn
split, class mix / all-cars, approach split) — reported in
`demand.assumptions`, never silent (AGENTS §7 "If defaults are used, label
them"). At junctions where an assumed movement does not exist (a T-junction's
stem has no through turn, for example) the split is restricted to the
movements that DO exist, the missing share is redistributed proportionally,
and the result is reported as `turn_split_adjusted` with per-approach values —
totals are preserved exactly. `time_end` may be `24:00`. Common header aliases
(`vehicles`, `volume`, `cars`, `start`, …) resolve automatically and are
reported in `demand.notes`; per-lane rows sharing an approach + exact window
are summed.

`200` → `{"demand": DemandSummary}` — includes `format`, `assumptions`, and
per-period status; `no_data` periods must be filled by the user: optimize
refuses them (stop and ask).

A CSV that fails to parse is `400` with the same `valid`/`errors` body style as
the edits endpoint, **not** the shared envelope — the upload page renders one
row per `CsvError`:

```json
{"valid": false,
 "errors": [{"code": "CSV_BAD_COUNT", "row": 5, "message": "count must be >= 0"}]}
```

Its every other failure (unusable labels after mapping, a bad
`turn_split`/`counts_unit` form field, a non-UTF-8 file) uses the shared
envelope. Errors: `400 VALIDATION`, `404 NOT_FOUND`, `409 PRECONDITION` (no
network built yet).

### GET /projects/{id}/demand
`200` → `{"demand": DemandSummary, "approach_map": {...}}` · `404`

### POST /projects/{id}/simulate
Body: `{"period_id": "am_peak", "scenario": "before"}` — `scenario` optional,
`"before"` (default) = current network with its existing/absent control.
Preconditions: network + demand ready (`409 PRECONDITION` otherwise).

`202` → Job. `result` on done:
```json
{"period_id": "am_peak", "scenario": "before", "metrics": Metrics,
 "validation": GehReport}
```

### POST /projects/{id}/optimize
Body: `{"periods": ["am_peak", "pm_peak"], "seeds": 3, "cycle_s": 180,
"period_cycles": {"am_peak": 180, "night": 120}, "min_hold_s": 20,
"baseline": {"mode": "entered", "greens": [40, 30, 20, 10]}}` — all optional.
Defaults: **every period in the stored demand summary** — `no_data` periods are
skipped and listed in `result.skipped_periods`, never simulated with invented
demand; `seeds` = config default (max 5); cycle chosen by Webster unless set;
`min_hold_s` = `config.MIN_HOLD_S` (10 s); `baseline.mode` = `"unregulated"`.
`cycle_s` fixes the cycle for every period in the request; `period_cycles`
overrides per period — the ANDAR field workflow (the operator sets the cycle,
e.g. 180 s, and the optimizer splits it across the phase plan's phases by
demand; results carry `plan.cycle_source = "operator"`). Bounds still apply
(`MIN_CYCLE_S..MAX_CYCLE_S`).
`min_hold_s` is the operator clamp on how long each direction is held: every
phase green is at least that long, so the cycle grows to `K × (hold +
clearance)` when demand alone would choose a shorter one. It must be inside
`config.MIN_HOLD_MIN..MIN_HOLD_MAX` (7–40 s); a hold that cannot fit the phase
count inside the requested cycle (or `MAX_CYCLE_S`) is refused with a plain
`400 VALIDATION` message ("minimum hold X s does not fit K phases within a Y s
cycle — lower the hold or raise the cycle"). Never silently clamped.

`baseline` is the comparison recorded for diagnostics. Operator screens do not
show it; the plan output is the best rotation the tool can produce. Modes:
- `"unregulated"` (default, whatever the map says the junction is): no active
  control. A `traffic_light` junction is rebuilt as `priority` for this run.
- `"imported"`: the net exactly as imported (an existing signal keeps its own
  program).
- `"entered"`: your current plan — `greens` holds one green per derived phase,
  in the phase plan's order; each 1–120 s. The count must equal the number of
  phases (`GET /phases`); a mismatch or an out-of-range green is a plain
  `400 VALIDATION` ("baseline mode 'entered' needs 4 green durations (one per
  phase), got 2"). The compared cycle is `sum(greens) + K × (yellow + all-red)`.
  `greens` with any other mode is also refused. Never silently padded or
  clamped.

`202` → Job. `result` on done:
```json
{"periods": [PlanOutput], "cache_hits": 12, "wall_time_s": 231.4,
 "objective": "min w1*avg_delay + w2*avg_queue - w3*throughput",
 "weights": {"w1": 1.0, "w2": 1.0, "w3": 0.05}}
```
Periods with `no_data` or demand no single-approach plan can serve are skipped
and listed in `result.skipped_periods` with a message — never silently
optimized. An over-capacity entry also carries its
`recommendation: Recommendation` (`kind = "not_feasible"`), and its `message`
is that same text (total Y plus each arm's flow ratio, busiest first).

Each raw per-period result (additive, persisted with the job and served by
`GET /projects/{id}/results/{result_id}`) also carries
`"recommendation": Recommendation` (`apply_rotation` / `keep_current` from the
two measured scores) and its plan text gains a final
`Recommendation: <text>` line, so a printout carries the verdict.
It also carries
`"phases": [{"name", "movements"}]` — the phase plan the split was built from,
in the same order as `plan.phases`: the stored `net/phases.json` when present,
otherwise the per-approach default from `GET /phases`.
It also carries `"constraints": TimingConstraints` (above) and its plan text
gains a `Why:` line naming the bound that shaped the cycle ("Short cycles keep
delay low at this traffic volume.", "Minimum hold 20 s applied — the cycle grew
to fit it.", "Fixed cycle 180 s applied."). Older stored results have neither,
and the plan text then has no `Why:` line.
It also carries `"baseline": BaselineInfo` (above), and its plan text gains
`Compared with: <description>` after `Expected:` and before the closing
`Recommendation:` line. A stored result from before explicit baselines shows no
such line rather than an invented one.

### GET /jobs/{job_id}
`200` → Job (lifecycle above) · `404`

### GET /projects/{id}/results
`200` → `{"results": [{"id": "j_<8hex>", "kind": "simulate"|"optimize",
"created_at": ..., "periods": [...]}]}`
The result id **is** the id of the job that produced it (`j_<8hex>`): there is no
separate `r_...` id (a result file is named after its job).

### GET /projects/{id}/results/{result_id}
`200` → the stored `result` payload of that job (`result_id` is that job id) · `404`

### GET /projects/{id}/plans
Latest recommendation per period:
`200` → `{"generated_at": ..., "plans": [PlanOutput], "note":
"simulated estimates — validate with field observations"}`
`404` if no optimization has run yet.

### POST /projects/{id}/periods/{period_id}/animation
Record (or read the cache of) a short FCD clip for the in-app player:
`200` → `{period_id, period_label, window, duration_s, sample_s, bounds,
types, edges, frames}` where each frame is `{t, vehicles: [[x, y, angle,
typeIndex], ...]}`. Cached in the period workdir by the flow/program bytes.
`404`/`409` follow the same rules as `/play`; `500 SUMO_FAILED` when SUMO
cannot record the clip.

### POST /projects/{id}/periods/{period_id}/play
Local desktop app only: launch the stored period plan in `sumo-gui`.
`200` → `{"status": "launched", "period_id": ..., "message": "SUMO simulation opened in a new window."}`
`404` when the latest optimization has no plan for that period ·
`409 PRECONDITION` when the simulation files are gone or `sumo-gui` is not
available (cloud/headless installs) · `500 SUMO_FAILED` when SUMO rejects the
generated program.

## Demo mode (no API involved)

The frontend build ships static JSON copies under `/demo/` (from `data/demo/`):
`/demo/index.json` (project list) and `/demo/<slug>/{project,network,demand,
results,plans}.json` — byte-for-byte the same shapes as the endpoints above.
When `/health` is unreachable, the frontend renders these read-only with a
"Backend offline — demo mode" banner (AGENTS §11).
