/**
 * TypeScript mirror of `docs/api.md` — the API contract is the source of truth
 * (AGENTS.md §12). Field names are copied EXACTLY as the contract spells them
 * (snake_case, weights keyed `w1`/`w2`/`w3`); do not "fix" them here.
 *
 * If the contract and this file disagree, the contract wins: change
 * `docs/api.md` first, then this file in the same change.
 *
 * Additive fields (the live API emits more than the doc examples show) are
 * marked `additive` with the audit row that documents them, e.g.
 * `docs/evidence/phase3-api-audit.txt` DRIFT-9.
 */

// --- Primitives --------------------------------------------------------------

/** ISO-8601 UTC timestamp, e.g. `"2026-12-07T03:54:40+00:00"`. */
export type IsoDateTime = string

/** Area of one intersection in WGS84 degrees. Max 0.5 km² (AREA_TOO_LARGE). */
export interface BBox {
  min_lon: number
  min_lat: number
  max_lon: number
  max_lat: number
}

/** The documented envelope codes (plus `NETWORK`, which is client-side only). */
export type ApiErrorCode =
  | 'VALIDATION'
  | 'OVERPASS_FAILED'
  | 'AREA_TOO_LARGE'
  | 'NOT_FOUND'
  | 'PRECONDITION'
  | 'JOB_RUNNING'
  | 'SUMO_FAILED'
  | 'INTERNAL'
  | 'EDIT_FAILED'
  /** Never produced by the API: the backend could not be reached at all. */
  | 'NETWORK'

/**
 * The one shape of every non-2xx response, apart from the documented
 * row-level `valid: false` bodies of the edits and demand endpoints.
 */
export interface ApiErrorEnvelope {
  error: {
    code: ApiErrorCode
    message: string
    details: string[]
  }
}

// --- Projects ----------------------------------------------------------------

export type ProjectStatus = 'new' | 'network_ready' | 'demand_ready'

export interface Project {
  /** `"p_<8hex>"` */
  id: string
  name: string
  source: 'bbox' | 'osm_file'
  created_at: IsoDateTime
  /** The selected target junction, or null before one is chosen. */
  junction_id: string | null
  status: ProjectStatus
}

export interface JunctionCandidate {
  id: string
  label: string
  incoming_edges: number
  junction_type: string
}

export interface CreateProjectRequest {
  name: string
  bbox: BBox
}

export interface CreateProjectResponse {
  project: Project
  junction_candidates: JunctionCandidate[]
}

export interface ProjectResponse {
  project: Project
}

export interface ProjectListResponse {
  projects: Project[]
}

export interface SwitchJunctionRequest {
  junction_id: string
}

export interface SwitchJunctionResponse {
  project: Project
  /**
   * Present when the switch cleared the stored demand (different junction was
   * selected); absent for a no-op switch.
   */
  note?: string
}

export interface HealthResponse {
  status: string
  sumo_version: string
  cpu_workers: number
  /** `field` is the small installed-app budget; `thorough` is development. */
  profile: 'field' | 'thorough'
}

// --- Network edits (the closed set of 5, AGENTS.md §8) -----------------------

export type JunctionType = 'traffic_light' | 'priority' | 'unregulated'

export interface SetLaneCountOp {
  op: 'set_lane_count'
  edge_id: string
  /** 1..8 */
  count: number
}

export interface SetSpeedOp {
  op: 'set_speed'
  edge_id: string
  /** 5..100 km/h */
  speed_kmh: number
}

export interface ToggleOneWayOp {
  op: 'toggle_one_way'
  edge_id: string
}

export interface SetTurnPermissionOp {
  op: 'set_turn_permission'
  from_edge: string
  to_edge: string
  allowed: boolean
}

export interface SetJunctionTypeOp {
  op: 'set_junction_type'
  junction_id: string
  jtype: JunctionType
}

/** Discriminated on `op`. No other operation exists; do not add one here. */
export type EditOp =
  | SetLaneCountOp
  | SetSpeedOp
  | ToggleOneWayOp
  | SetTurnPermissionOp
  | SetJunctionTypeOp

export interface EditsState {
  ops: EditOp[]
  network_version: number
}

/** One rejected edit, in the contract's 400 `valid: false` body. */
export interface EditFailure {
  code: string
  message: string
  details: string[]
}

/** `200` body: the edited network is live. */
export interface EditsApplied {
  project: Project
  network_version: number
  valid: true
  errors: []
  /** additive: plain-language hints about an applied edit (audit DRIFT-9). */
  notes: string[]
}

/** `400` body: the previous valid network and stored ops list are unchanged. */
export interface EditsRejected {
  valid: false
  errors: EditFailure[]
}

export type EditsResult = EditsApplied | EditsRejected

// --- Intersection curation (docs/api.md GET/POST /intersection) --------------

export type IntersectionRole = 'entering' | 'exiting' | 'excluded'

/** One curated edge: its human name (or null) and its role. */
export interface IntersectionEdge {
  name: string | null
  role: IntersectionRole
}

/** The full curation document, stored at `<project>/net/intersection.json`. */
export interface IntersectionDoc {
  center_junctions: string[]
  edges: Record<string, IntersectionEdge>
  phase_order: string[]
}

/** One kept arm touching the centre (excluded arms are never listed). */
export interface IntersectionArm {
  edge: string
  name: string | null
  role: IntersectionRole
  lanes: number
  from_label: string | null
}

/** `GET`/`POST /projects/{id}/intersection` body. */
export interface IntersectionResponse {
  intersection: IntersectionDoc
  arms: IntersectionArm[]
  /** Plain-language notes, rendered verbatim. */
  warnings: string[]
  /** POST only: present when saving changed the kept entering arms. */
  note?: string | null
}

// --- Demand ------------------------------------------------------------------

/** One row error from a rejected CSV, 1-based physical line (header = 1). */
export interface CsvError {
  code: string
  row: number
  message: string
}

export interface PeriodSummary {
  id: string
  label: string
  /** `"07:00-09:00"` */
  window: string
  status: 'complete' | 'no_data'
  total_vehicles: number
  covered_minutes: number
  /** Period rows the upload left empty; labeled "assumed" in the UI. */
  assumed_zero: string[]
}

export type AssumptionKind =
  | 'class_all_car'
  | 'class_mix'
  | 'turn_split'
  | 'approach_split'
  | 'counts_unit'
  /** Restriction of `turn_split` to the movements a junction really has (T.1). */
  | 'turn_split_adjusted'

/** One `Assumption.values` entry: a number/string, or a movement map (T.1). */
export type AssumptionValue = number | string | Record<string, number>

/** Every inferred demand dimension; rendered (labeled "assumed") in the UI. */
export interface Assumption {
  kind: AssumptionKind
  /** One human sentence. */
  detail: string
  /** True when the UI lets the user change it and resubmit the upload. */
  editable: boolean
  /**
   * e.g. `{"T": 0.70, "R": 0.15, "L": 0.15}`; `turn_split_adjusted` carries one
   * movement map per approach, e.g. `{"N": {"L": 0.5, "R": 0.5}}`.
   */
  values: Record<string, AssumptionValue> | null
}

export type DemandFormat = 'full' | 'simple_approach' | 'simple_intersection'

export interface DemandSummary {
  valid: boolean
  errors: CsvError[]
  intersection_id: string | null
  format: DemandFormat
  classes_present: string[]
  periods: PeriodSummary[]
  /** Empty for full-format data. */
  assumptions: Assumption[]
  /** e.g. resolved header aliases summed as one approach. */
  notes: string[]
}

/** `200` body of POST /projects/{id}/demand. */
export interface DemandResponse {
  demand: DemandSummary
  /** GET only: the approach-label mapping in force (CSV label -> network label). */
  approach_map?: Record<string, string>
}

/** `400` body of a rejected CSV upload (row-level, not the shared envelope). */
export interface DemandRejected {
  valid: false
  errors: CsvError[]
}

/** Multipart options for POST /projects/{id}/demand. */
export interface DemandUploadOptions {
  /** `{"NE": "N"}` — remap CSV approach labels to network labels. */
  approach_map?: Record<string, string>
  /** `{"T": 0.7, "R": 0.15, "L": 0.15}` — sent as JSON text. */
  turn_split?: Record<string, number>
  /** Fill the vehicle-class mix from the PH assumption instead of all-cars. */
  assume_ph_mix?: boolean
  /** `"vehicles"` (default) | `"vph"` — hourly rates converted per bin. */
  counts_unit?: 'vehicles' | 'vph'
}

// --- Network geometry --------------------------------------------------------

export interface Lane {
  index: number
  speed_kmh: number
  /** SUMO vClasses allowed on this lane, e.g. `["passenger"]`. */
  allows: string[]
}

export interface Junction {
  id: string
  type: string
  lon: number
  lat: number
}

export interface Edge {
  id: string
  from_junction: string
  to_junction: string
  name: string
  lane_count: number
  speed_kmh: number
  one_way: boolean
  /** Present only for edges touching the selected junction (`N`/`E`/`S`/`W`). */
  label?: string
  /** `[[lon, lat], ...]` */
  shape: [number, number][]
  lanes: Lane[]
}

export interface Turn {
  from_edge: string
  to_edge: string
  turn: string
  from_label: string
  to_label: string
}

/** `GET /projects/{id}/network` body. */
export interface NetworkGeometry {
  junctions: Junction[]
  edges: Edge[]
  turns: Turn[]
  junction_id: string
  network_version: number
  /**
   * Plain-language notes the viewer shows; a diagonal arm is rendered but left
   * unlabelled and listed here (docs/api.md). Optional so a stale payload or a
   * demo fixture without it still type-checks.
   */
  warnings?: string[]
}

// --- Metrics and validation --------------------------------------------------

/**
 * The 15 documented `Metrics` fields. `before`/`after` in a `PlanOutput` carry
 * the same body (the Phase 3 alignment made them full `Metrics`).
 */
export interface Metrics {
  avg_delay_s: number
  avg_delay_per_approach: Record<string, number>
  avg_queue_veh: number
  max_queue_veh: number
  queue_per_approach: Record<string, number>
  throughput_vph: number
  inserted: number
  completed: number
  teleports: number
  collisions: number
  warmup_s: number
  eval_s: number
  seeds: number[]
  score: number
  /** `{"w1": .., "w2": .., "w3": ..}` */
  weights: Record<string, number>
  /**
   * additive (audit DRIFT-9): sample std of the per-seed scores, where a run
   * produced them. `before`/`after` copies may omit it.
   */
  score_std?: number
  /**
   * additive (audit DRIFT-9): simulated movement counts the GEH report was
   * computed from, keyed `"N/T"` (approach/turn).
   */
  counts?: Record<string, number>
}

export type GehStatus = 'matches' | 'does_not_match' | 'no_data'

/** The granularity of the uploaded data the report was computed at. */
export type GehLevel = 'turn' | 'approach' | 'intersection'

export interface GehPair {
  approach: string
  /** `""` at coarser levels than `turn`. */
  turn: string
  observed: number
  simulated: number
  geh: number
}

export interface GehReport {
  status: GehStatus
  level: GehLevel
  pct_under_5: number
  pairs: GehPair[]
}

// --- Plans -------------------------------------------------------------------

/**
 * One green phase of a signalized plan. A phase serves exactly ONE approach:
 * every movement shares its `from_edge`, so the phase's turns cannot conflict
 * and the field instruction stays one sentence ("Hold Northbound").
 */
export interface Phase {
  /** Operator-facing approach name: "Northbound", "X Street", "Arm <edge>". */
  name: string
  green_s: number
  left_turns: 'permitted'
  /** `[[from_edge, to_edge], ...]` — real turns of the one approach served. */
  movements: [string, string][]
}

/**
 * One phase of the editable phase plan (`GET`/`POST /projects/{id}/phases`).
 * It carries the stable id and no timing: the optimizer splits the cycle.
 */
export interface PhasePlanEntry {
  id: string
  name: string
  /** `[[from_edge, to_edge], ...]` — all share this phase's one from-edge. */
  movements: [string, string][]
}

/** Body of `POST /projects/{id}/phases`: the FULL list, never a delta. */
export interface PhasePlanRequest {
  phases: PhasePlanEntry[]
}

/** `GET`/`POST /projects/{id}/phases` body (docs/api.md). */
export interface PhasesResponse {
  /** One phase per approach, in rotation order. */
  phases: PhasePlanEntry[]
  /** `stored` = a human saved this plan; `default` = per-approach default. */
  source: 'stored' | 'default'
  /** Real movements no phase lists; they are never green. */
  unassigned: [string, string][]
  /** Plain-language notes, rendered verbatim. */
  warnings: string[]
}

export interface TimingPlan {
  cycle_s: number
  yellow_s: number
  all_red_s: number
  /** `operator` = a human set the cycle and the optimizer split it by demand. */
  cycle_source: 'webster' | 'operator'
  phases: Phase[]
  min_green_s: number
  max_cycle_s: number
}

export type PlanKind = 'signalized' | 'enforcer'

/** The operator clamps that shaped a plan (`optimize` result, additive). */
export interface TimingConstraints {
  /** The hold used: max(configured minimum green, requested hold), seconds. */
  min_hold_s: number
  max_cycle_s: number
  /** The operator's fixed cycle, or null when Webster chose the cycle. */
  fixed_cycle_s: number | null
  /** Bounds that actually shaped the chosen plan; empty = Webster optimum. */
  binding: Array<'min_hold' | 'max_cycle' | 'fixed_cycle'>
}

export type DemandBasis = 'observed (full)' | 'observed totals + assumed splits'

export interface Improvement {
  delay_delta_s: number
  queue_delta_veh: number
  throughput_delta_vph: number
}

export type RecommendationKind =
  | 'apply_rotation'
  | 'keep_current'
  | 'not_feasible'

/**
 * What the recommended plan is compared with (`POST /optimize` body
 * `baseline.mode`). `unregulated` = no signal or officer (default);
 * `imported` = the net exactly as imported; `entered` = the operator's own
 * current greens, sent in `greens`.
 */
export type BaselineMode = 'unregulated' | 'imported' | 'entered'

/** One entered green, aligned with the derived phase plan's order. */
export interface BaselineRequest {
  mode: BaselineMode
  /** Only for `entered`: one green per phase, seconds. */
  greens?: number[]
}

/**
 * The explicit baseline carried with an optimize result (`baseline` on the raw
 * period result and on a plan). `description` is finished product copy for the
 * "Compared with:" line; `phases` is empty unless the mode is `entered`.
 */
export interface BaselineInfo {
  mode: BaselineMode
  description: string
  /** The compared programme's cycle, or null when it has none. */
  cycle_s: number | null
  phases: Array<{ name: string; green_s: number }>
}

/**
 * The one-line verdict for a period (docs/api.md `Recommendation`). `text` is
 * product copy from the backend: render it verbatim and never reword it.
 */
export interface Recommendation {
  kind: RecommendationKind
  text: string
}

export interface PlanOutput {
  period_id: string
  period_label: string
  window: string
  kind: PlanKind
  plan: TimingPlan
  /**
   * additive: which bound shaped the cycle and the values used. Absent on
   * results stored before operator timing clamps existed.
   */
  constraints?: TimingConstraints
  /**
   * additive: what the plan was compared with. Absent on results stored before
   * explicit baselines existed (no "Compared with:" line then).
   */
  baseline?: BaselineInfo
  /** Human-executable plan text; rendered verbatim, never reworded. */
  text: string
  /** Additive: the verdict banner. Absent on results stored before verdicts. */
  recommendation?: Recommendation
  before: Metrics
  after: Metrics
  improvement: Improvement
  validation: GehReport
  demand_basis: DemandBasis
  /** Carried from the demand upload, labeled "assumed" in the UI. */
  assumptions: Assumption[]
  objective: string
  weights: Record<string, number>
  generated_at: IsoDateTime
}

export interface PlayResponse {
  status: 'launched'
  period_id: string
  message: string
}

/** One recorded SUMO frame: time and `[x, y, angle, typeIndex]` vehicles. */
export interface AnimationFrame {
  t: number
  vehicles: Array<[number, number, number, number]>
}

export interface AnimationEdge {
  id: string
  points: Array<[number, number]>
}

/** Compact recorded simulation for the in-app canvas player. */
export interface AnimationResponse {
  period_id: string
  period_label: string
  window: string
  duration_s: number
  sample_s: number
  bounds: { minX: number; minY: number; maxX: number; maxY: number }
  types: string[]
  edges: AnimationEdge[]
  frames: AnimationFrame[]
}

export interface PlansResponse {
  generated_at: IsoDateTime
  plans: PlanOutput[]
  note: string
}

// --- Jobs and results --------------------------------------------------------

export type JobKind = 'simulate' | 'optimize'

export type JobStatus = 'queued' | 'running' | 'done' | 'failed'

export interface Job {
  /** `"j_<8hex>"` */
  id: string
  kind: JobKind
  project_id: string
  status: JobStatus
  /** 0..100 */
  progress: number
  /** e.g. `"evaluating candidate 12/40"`. */
  step: string | null
  /**
   * The whole error envelope on failure (so the code is at
   * `job.error.error.code`, audit §C).
   */
  error: ApiErrorEnvelope | null
  /** Inline payload when done; typed per `kind` in `SimulateResult`/`OptimizeResult`. */
  result: SimulateResult | OptimizeResult | null
  created_at: IsoDateTime
  updated_at: IsoDateTime
}

export interface SimulateRequest {
  period_id: string
  /** `"before"` (default) = current network with its existing/absent control. */
  scenario?: string
}

/** `result` of a done simulate job. */
export interface SimulateResult {
  period_id: string
  scenario: string
  metrics: Metrics
  validation: GehReport
}

export interface OptimizeRequest {
  /** Omitted = every period in the stored demand summary. */
  periods?: string[]
  /** Max 5 (config default otherwise). */
  seeds?: number
  /** Fixes the cycle for every period in this request (operator workflow). */
  cycle_s?: number
  /** Overrides `cycle_s` per period. */
  period_cycles?: Record<string, number>
  /**
   * Minimum seconds each direction is held, 7..40 (backend default 10). Out of
   * range is a verbatim `400 VALIDATION`, never clamped client-side.
   */
  min_hold_s?: number
  /**
   * What to compare the plan with. Omitted = the server default
   * (`"unregulated"`, no signal or officer).
   */
  baseline?: BaselineRequest
}

export interface SkippedPeriod {
  id: string
  message: string
  /** Additive: `not_feasible` verdict for an over-capacity period. */
  recommendation?: Recommendation
}

/** `result` of a done optimize job. */
export interface OptimizeResult {
  periods: PlanOutput[]
  /** `no_data` (or over-capacity) periods, always listed, never invented. */
  skipped_periods: SkippedPeriod[]
  cache_hits: number
  wall_time_s: number
  objective: string
  weights: Record<string, number>
}

/** One persisted result. Its `id` **is** the id of the job that produced it. */
export interface ResultSummary {
  id: string
  kind: JobKind
  created_at: IsoDateTime
  /** Period ids the payload covers. */
  periods: string[]
}

export interface ResultsResponse {
  results: ResultSummary[]
}
