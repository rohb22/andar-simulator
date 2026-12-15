/**
 * Typed client for `docs/api.md`. The ONE place that knows the API base URL,
 * the error envelope, and the multipart shapes — pages never call `fetch`.
 *
 * The base URL comes from `VITE_API_URL` (`.env`, see `.env.example`). It is
 * read at import time, but a missing value only throws when a call is made, so
 * a build or a demo-mode render without a backend still works.
 */

import type {
  ApiErrorCode,
  ApiErrorEnvelope,
  CreateProjectRequest,
  CreateProjectResponse,
  CsvError,
  DemandResponse,
  DemandSummary,
  DemandUploadOptions,
  EditFailure,
  EditOp,
  EditsApplied,
  EditsState,
  HealthResponse,
  IntersectionDoc,
  IntersectionResponse,
  Job,
  NetworkGeometry,
  OptimizeRequest,
  OptimizeResult,
  PhasePlanRequest,
  PhasesResponse,
  PlayResponse,
  AnimationResponse,
  PlansResponse,
  ProjectListResponse,
  ProjectResponse,
  ResultsResponse,
  SimulateRequest,
  SimulateResult,
  SwitchJunctionResponse,
} from './types'

const BASE = import.meta.env.VITE_API_URL

/**
 * A failed API call, carrying the contract's error envelope.
 *
 * `code`/`details` come from the envelope. The documented row-level
 * `valid: false` 400 bodies are mapped onto the same class: a rejected CSV
 * keeps its per-row `CsvError`s in `csvErrors`, a rejected edit list is
 * summarized as `EDIT_FAILED` with the backend's `details` lines.
 */
export class ApiError extends Error {
  readonly code: ApiErrorCode
  readonly details: string[]
  /** HTTP status; `0` for a network failure that never reached the API. */
  readonly status: number
  /** Row-level errors of a rejected CSV upload (empty otherwise). */
  readonly csvErrors: CsvError[]
  /** The parsed response body, for anything this class does not model. */
  readonly body: unknown

  constructor(
    code: ApiErrorCode,
    message: string,
    details: string[] = [],
    status = 0,
    csvErrors: CsvError[] = [],
    body: unknown = null,
  ) {
    super(message)
    this.name = 'ApiError'
    this.code = code
    this.details = details
    this.status = status
    this.csvErrors = csvErrors
    this.body = body
  }
}

// --- Error body parsing (pure, no network) -----------------------------------

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function asString(value: unknown): string | null {
  return typeof value === 'string' ? value : null
}

/** The shared envelope, or null when the body is a documented exception. */
export function parseErrorEnvelope(body: unknown): ApiErrorEnvelope | null {
  if (!isRecord(body) || !isRecord(body.error)) return null
  const code = asString(body.error.code)
  const message = asString(body.error.message)
  if (code === null || message === null) return null
  const rawDetails = body.error.details
  return {
    error: {
      code: code as ApiErrorCode,
      message,
      details: Array.isArray(rawDetails) ? rawDetails.map(String) : [],
    },
  }
}

/** The per-row `CsvError`s of a rejected demand upload (empty otherwise). */
export function parseCsvErrors(body: unknown): CsvError[] {
  if (!isRecord(body) || body.valid !== false || !Array.isArray(body.errors)) {
    return []
  }
  const rows: CsvError[] = []
  for (const entry of body.errors) {
    // Edit failures have no `row`; only CSV rows are collected here.
    if (!isRecord(entry) || typeof entry.row !== 'number') continue
    rows.push({
      code: asString(entry.code) ?? 'CSV_INVALID',
      row: entry.row,
      message: asString(entry.message) ?? 'invalid row',
    })
  }
  return rows
}

/** The `EDIT_FAILED` entries of a rejected edits body (empty otherwise). */
export function parseEditFailures(body: unknown): EditFailure[] {
  if (!isRecord(body) || body.valid !== false || !Array.isArray(body.errors)) {
    return []
  }
  const failures: EditFailure[] = []
  for (const entry of body.errors) {
    if (!isRecord(entry)) continue
    const code = asString(entry.code)
    const message = asString(entry.message)
    if (code === null || message === null) continue
    const details = Array.isArray(entry.details) ? entry.details.map(String) : []
    failures.push({ code, message, details })
  }
  return failures
}

function codeForStatus(status: number): ApiErrorCode {
  switch (status) {
    case 400:
      return 'VALIDATION'
    case 404:
      return 'NOT_FOUND'
    case 409:
      return 'PRECONDITION'
    default:
      return 'INTERNAL'
  }
}

/**
 * Turn any non-2xx body into an `ApiError`: the shared envelope first, then the
 * two documented row-level bodies, then a status-only fallback. Pure, so the
 * smoke test can exercise it without a server.
 */
export function apiErrorFromBody(body: unknown, status = 0): ApiError {
  const envelope = parseErrorEnvelope(body)
  if (envelope !== null) {
    return new ApiError(
      envelope.error.code,
      envelope.error.message,
      envelope.error.details,
      status,
      [],
      body,
    )
  }

  const csvErrors = parseCsvErrors(body)
  if (csvErrors.length > 0) {
    return new ApiError(
      'VALIDATION',
      csvErrors[0].message,
      csvErrors.map((row) => `row ${row.row} [${row.code}]: ${row.message}`),
      status,
      csvErrors,
      body,
    )
  }

  const editFailures = parseEditFailures(body)
  if (editFailures.length > 0) {
    return new ApiError(
      'EDIT_FAILED',
      editFailures[0].message,
      editFailures.flatMap((failure) =>
        failure.details.length > 0 ? failure.details : [failure.message],
      ),
      status,
      [],
      body,
    )
  }

  return new ApiError(
    codeForStatus(status),
    status === 0 ? 'request failed' : `request failed with HTTP ${status}`,
    [],
    status,
    [],
    body,
  )
}

// --- Transport ---------------------------------------------------------------

function baseUrl(): string {
  if (typeof BASE !== 'string') {
    throw new Error(
      'VITE_API_URL is not set — copy frontend/.env.example to frontend/.env and ' +
        'point it at the backend (e.g. http://127.0.0.1:8000)',
    )
  }
  // An explicitly empty value means "same origin": the installed desktop app
  // serves the built frontend and the API from one localhost process.
  return BASE.trim().replace(/\/+$/, '')
}

async function readBody(response: Response): Promise<unknown> {
  const text = await response.text()
  if (text.trim() === '') return null
  try {
    return JSON.parse(text) as unknown
  } catch {
    return text
  }
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const url = baseUrl() + path
  let response: Response
  try {
    response = await fetch(url, init)
  } catch (cause) {
    const reason = cause instanceof Error ? cause.message : String(cause)
    throw new ApiError(
      'NETWORK',
      `cannot reach the backend at ${url} — ${reason}`,
      [reason],
      0,
    )
  }

  const body = await readBody(response)
  if (!response.ok) throw apiErrorFromBody(body, response.status)
  return body as T
}

function get<T>(path: string, signal?: AbortSignal): Promise<T> {
  return call<T>(path, signal === undefined ? { method: 'GET' } : { method: 'GET', signal })
}

function sendJson<T>(method: 'POST', path: string, payload: unknown): Promise<T> {
  return call<T>(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

function sendMultipart<T>(path: string, form: FormData): Promise<T> {
  // No Content-Type header: the browser adds the multipart boundary.
  return call<T>(path, { method: 'POST', body: form })
}

function projectPath(projectId: string, suffix = ''): string {
  return `/projects/${encodeURIComponent(projectId)}${suffix}`
}

// --- Multipart builders ------------------------------------------------------

/** `POST /projects` multipart body: `name` + an `.osm`/`.osm.xml` file. */
export function createProjectFormData(name: string, osmFile: File): FormData {
  const form = new FormData()
  form.append('name', name)
  form.append('osm_file', osmFile)
  return form
}

/** `POST /projects/{id}/demand` multipart body: the CSV plus labeled options. */
export function demandFormData(
  csvFile: File,
  options: DemandUploadOptions = {},
): FormData {
  const form = new FormData()
  form.append('csv_file', csvFile)
  if (options.approach_map !== undefined) {
    form.append('approach_map', JSON.stringify(options.approach_map))
  }
  if (options.turn_split !== undefined) {
    form.append('turn_split', JSON.stringify(options.turn_split))
  }
  if (options.assume_ph_mix !== undefined) {
    form.append('assume_ph_mix', options.assume_ph_mix ? 'true' : 'false')
  }
  if (options.counts_unit !== undefined) {
    form.append('counts_unit', options.counts_unit)
  }
  return form
}

// --- Endpoints (docs/api.md) -------------------------------------------------

/**
 * GET /health. The optional `signal` lets the app probe the backend with a
 * short timeout (Task 4.8): the abort surfaces as the usual `NETWORK`
 * `ApiError`, so "did not answer in time" is handled like "unreachable".
 */
export function health(signal?: AbortSignal): Promise<HealthResponse> {
  return get<HealthResponse>('/health', signal)
}

/** POST /projects (JSON body, bbox → backend fetches OSM via Overpass). */
export function createProject(
  input: CreateProjectRequest,
): Promise<CreateProjectResponse> {
  return sendJson<CreateProjectResponse>('POST', '/projects', input)
}

/** POST /projects (multipart: `name` + `osm_file`). */
export function createProjectMultipart(
  form: FormData,
): Promise<CreateProjectResponse> {
  return sendMultipart<CreateProjectResponse>('/projects', form)
}

/** GET /projects */
export function listProjects(): Promise<ProjectListResponse> {
  return get<ProjectListResponse>('/projects')
}

/** GET /projects/{id} */
export function getProject(projectId: string): Promise<ProjectResponse> {
  return get<ProjectResponse>(projectPath(projectId))
}

/**
 * DELETE /projects/{id} — removes the project row, its jobs and its folder.
 * `204` has no body, so this resolves `void`. A project with a queued/running
 * job is refused with `409 JOB_RUNNING` (render that message verbatim).
 */
export async function deleteProject(projectId: string): Promise<void> {
  await call<null>(projectPath(projectId), { method: 'DELETE' })
}

/** POST /projects/{id}/junction — clears stored demand when it changes. */
export function switchJunction(
  projectId: string,
  junctionId: string,
): Promise<SwitchJunctionResponse> {
  return sendJson<SwitchJunctionResponse>(
    'POST',
    projectPath(projectId, '/junction'),
    { junction_id: junctionId },
  )
}

/** GET /projects/{id}/network */
export function getNetwork(projectId: string): Promise<NetworkGeometry> {
  return get<NetworkGeometry>(projectPath(projectId, '/network'))
}

/** GET /projects/{id}/intersection — the curation, arms and warnings. */
export function getIntersection(
  projectId: string,
): Promise<IntersectionResponse> {
  return get<IntersectionResponse>(projectPath(projectId, '/intersection'))
}

/**
 * POST /projects/{id}/intersection — the FULL document, never a delta.
 * Saving a different kept entering arm set clears the stored demand and returns
 * a `note` saying so (render it verbatim).
 */
export function saveIntersection(
  projectId: string,
  body: IntersectionDoc,
): Promise<IntersectionResponse> {
  return sendJson<IntersectionResponse>(
    'POST',
    projectPath(projectId, '/intersection'),
    body,
  )
}

/** GET /projects/{id}/network/edits */
export function getEdits(projectId: string): Promise<EditsState> {
  return get<EditsState>(projectPath(projectId, '/network/edits'))
}

/**
 * POST /projects/{id}/network/edits — the FULL ops list, not a delta.
 * `[]` restores the OSM base. A rejected list throws `ApiError` (`EDIT_FAILED`)
 * and leaves the stored ops and network untouched.
 */
export function applyEdits(
  projectId: string,
  ops: EditOp[],
): Promise<EditsApplied> {
  return sendJson<EditsApplied>('POST', projectPath(projectId, '/network/edits'), {
    ops,
  })
}

/**
 * POST /projects/{id}/demand. A rejected CSV throws `ApiError` with every row
 * in `csvErrors` (code, row, message) — render them verbatim (AGENTS.md §7).
 */
export async function uploadDemand(
  projectId: string,
  form: FormData,
): Promise<DemandSummary> {
  const body = await sendMultipart<DemandResponse>(
    projectPath(projectId, '/demand'),
    form,
  )
  return body.demand
}

/** GET /projects/{id}/demand */
export function getDemand(projectId: string): Promise<DemandResponse> {
  return get<DemandResponse>(projectPath(projectId, '/demand'))
}

/** POST /projects/{id}/simulate — 202 + Job; poll `getJob`. */
export function simulate(
  projectId: string,
  input: SimulateRequest,
): Promise<Job> {
  return sendJson<Job>('POST', projectPath(projectId, '/simulate'), input)
}

/** POST /projects/{id}/optimize — 202 + Job; poll `getJob`. */
export function optimize(
  projectId: string,
  input: OptimizeRequest = {},
): Promise<Job> {
  return sendJson<Job>('POST', projectPath(projectId, '/optimize'), input)
}

/** GET /jobs/{job_id} */
export function getJob(jobId: string): Promise<Job> {
  return get<Job>(`/jobs/${encodeURIComponent(jobId)}`)
}

/** GET /projects/{id}/results — newest first; ids are `j_<8hex>` job ids. */
export function listResults(projectId: string): Promise<ResultsResponse> {
  return get<ResultsResponse>(projectPath(projectId, '/results'))
}

/** GET /projects/{id}/results/{result_id} — the stored job result payload. */
export function getResult(
  projectId: string,
  resultId: string,
): Promise<SimulateResult | OptimizeResult> {
  return get<SimulateResult | OptimizeResult>(
    projectPath(projectId, `/results/${encodeURIComponent(resultId)}`),
  )
}

/** GET /projects/{id}/phases — stored plan, or the per-approach default. */
export function getPhases(projectId: string): Promise<PhasesResponse> {
  return get<PhasesResponse>(projectPath(projectId, '/phases'))
}

/**
 * POST /projects/{id}/phases — the FULL list, not a delta (same semantics as
 * edits). A rejected list throws `ApiError` (`VALIDATION`) and leaves the
 * previous plan untouched; render the message and `details` verbatim.
 */
export function savePhases(
  projectId: string,
  body: PhasePlanRequest,
): Promise<PhasesResponse> {
  return sendJson<PhasesResponse>(
    'POST',
    projectPath(projectId, '/phases'),
    body,
  )
}

/** GET /projects/{id}/plans — latest recommendation per period. */
export function getPlans(projectId: string): Promise<PlansResponse> {
  return get<PlansResponse>(projectPath(projectId, '/plans'))
}

/**
 * Local desktop only: open the stored period plan in the SUMO GUI. The cloud
 * deployment never shows the button (no display on the server).
 */
export function playPeriod(
  projectId: string,
  periodId: string,
): Promise<PlayResponse> {
  return call<PlayResponse>(
    projectPath(projectId, `/periods/${encodeURIComponent(periodId)}/play`),
    { method: 'POST' },
  )
}

/** Record (or read the cache of) one period's in-app simulation clip. */
export function getAnimation(
  projectId: string,
  periodId: string,
): Promise<AnimationResponse> {
  return call<AnimationResponse>(
    projectPath(projectId, `/periods/${encodeURIComponent(periodId)}/animation`),
    { method: 'POST' },
  )
}

/** Narrow a job/result payload: optimize results carry `periods`, simulate one. */
export function isOptimizeResult(
  result: SimulateResult | OptimizeResult,
): result is OptimizeResult {
  return Array.isArray((result as OptimizeResult).periods)
}
