/**
 * Read-only demo data (AGENTS.md §11): when the backend is unreachable the UI
 * renders static JSON shipped with the build, never a blank screen.
 *
 * Files live under the Vite base URL, `public/demo/` (copied from
 * `data/demo/` in Phase 5):
 *   `/demo/index.json`                  — the demo project list
 *   `/demo/<slug>/project.json`         — GET /projects/{id} body
 *   `/demo/<slug>/network.json`         — GET /projects/{id}/network body
 *   `/demo/<slug>/demand.json`          — GET /projects/{id}/demand body
 *   `/demo/<slug>/results.json`         — GET .../results list + newest payload
 *   `/demo/<slug>/plans.json`           — GET /projects/{id}/plans body
 *
 * The payloads use the same types as the live API: demo mode changes where the
 * bytes come from, never their shape. Nothing is recomputed here.
 */

import type {
  DemandResponse,
  NetworkGeometry,
  OptimizeResult,
  PlansResponse,
  Project,
  ProjectResponse,
  ResultSummary,
  SimulateResult,
} from './types'

const DEMO_ROOT = `${import.meta.env.BASE_URL}demo`

/** One entry of `/demo/index.json`. */
export interface DemoProjectEntry {
  /** Folder name under `/demo/`; the demo analogue of a project id. */
  slug: string
  project: Project
}

export interface DemoIndex {
  projects: DemoProjectEntry[]
}

/**
 * `/demo/<slug>/results.json`.
 *
 * The list is the `GET /projects/{id}/results` body; `latest` is the stored
 * `result` payload of the newest job (the `GET .../results/{id}` body), so the
 * results page can render before/after, GEH pairs and candidates without the
 * backend. Phase 5's exporter writes both keys.
 */
export interface DemoResultsFile {
  results: ResultSummary[]
  latest: SimulateResult | OptimizeResult | null
}

/** Every file of one demo project, typed. */
export interface DemoProject {
  slug: string
  project: Project
  network: NetworkGeometry
  demand: DemandResponse
  results: DemoResultsFile
  plans: PlansResponse
}

async function fetchJson<T>(file: string): Promise<T> {
  const url = `${DEMO_ROOT}/${file}`
  let response: Response
  try {
    response = await fetch(url)
  } catch (cause) {
    const reason = cause instanceof Error ? cause.message : String(cause)
    throw new Error(`demo data unreachable: ${url} (${reason})`)
  }
  if (!response.ok) {
    throw new Error(`demo data missing: ${url} returned HTTP ${response.status}`)
  }
  try {
    return (await response.json()) as T
  } catch {
    throw new Error(`demo data is not valid JSON: ${url}`)
  }
}

/** `/demo/index.json`. Throws a plain error naming the file when absent. */
export async function loadDemoIndex(): Promise<DemoIndex> {
  const body = await fetchJson<unknown>('index.json')
  if (
    typeof body !== 'object' ||
    body === null ||
    !Array.isArray((body as DemoIndex).projects)
  ) {
    throw new Error(
      'demo data invalid: index.json must be {"projects": [{"slug": ..., "project": ...}]}',
    )
  }
  return body as DemoIndex
}

/**
 * Every static file of one demo project, fetched in parallel. `slug` is a
 * folder name from `loadDemoIndex`, never user input — still encoded.
 */
export async function loadDemoProject(slug: string): Promise<DemoProject> {
  const folder = encodeURIComponent(slug)
  const [project, network, demand, results, plans] = await Promise.all([
    fetchJson<ProjectResponse>(`${folder}/project.json`),
    fetchJson<NetworkGeometry>(`${folder}/network.json`),
    fetchJson<DemandResponse>(`${folder}/demand.json`),
    fetchJson<DemoResultsFile>(`${folder}/results.json`),
    fetchJson<PlansResponse>(`${folder}/plans.json`),
  ])
  return {
    slug,
    project: project.project,
    network,
    demand,
    results,
    plans,
  }
}
