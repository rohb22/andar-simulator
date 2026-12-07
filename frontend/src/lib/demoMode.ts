/**
 * Pure demo-mode logic (Task 4.8, AGENTS.md §11). No React, no rendering: the
 * health-check timeout, the "is the backend down" classification, the read-only
 * tab table and the demo-card shape live here so they are unit-tested.
 *
 * Two honesty rules shape this module:
 *
 * 1. A backend that does not answer within the timeout is *offline*, full stop.
 *    The app then says so in a banner and never pretends live data is coming.
 * 2. Demo mode changes where the bytes come from (`api/demo.ts` statics), never
 *    their shape, and every create / run / optimize / edit control is disabled
 *    with {@link READ_ONLY_TOOLTIP} — never a silent no-op.
 */

import { ApiError } from '../api/client'
import type { DemoIndex } from '../api/demo'
import type { ProjectStatus } from '../api/types'

// --- Backend state -----------------------------------------------------------

/**
 * Where the app is in its relationship to the backend:
 *
 * - `checking` — the initial `/health` probe is in flight (at most 3 s);
 * - `live`     — `/health` answered, the normal API pages are used;
 * - `offline`  — the probe failed or timed out, read-only demo mode.
 */
export type BackendState = 'checking' | 'live' | 'offline'

/**
 * The global banner title. Exact wording matters: the served-static build is
 * grepped for it as evidence that demo mode shipped (Task 4.8 verify).
 */
export const READ_ONLY_BANNER = 'Backend offline — demo mode (read-only)'

/** Tooltip carried by every mutating control while the backend is down. */
export const READ_ONLY_TOOLTIP = 'demo mode — backend offline'

// --- Timeout helper ----------------------------------------------------------

/** A promise plus the abort handle of the operation behind it. */
export interface TimeoutTask<T> {
  promise: Promise<T>
  /** Abort the operation and reject the promise (used on unmount / a retry). */
  cancel: () => void
}

/**
 * Run `operation` with an `AbortSignal` that fires after `ms`, so `/health`
 * cannot hang the app on load (Task 4.8: 3 s). The operation receives the
 * signal and should pass it to `fetch`; whether or not it does, the timer
 * itself rejects with a client-side `NETWORK` `ApiError`, which the UI already
 * renders as "backend unreachable" (AGENTS.md §7/§11).
 *
 * The timer is cleared as soon as the operation settles, so a fast answer never
 * keeps a stray timeout alive. `cancel()` is idempotent: once the promise is
 * settled it only aborts the signal.
 */
export function withTimeout<T>(
  ms: number,
  operation: (signal: AbortSignal) => Promise<T>,
): TimeoutTask<T> {
  const controller = new AbortController()
  let settled = false
  let timer: ReturnType<typeof setTimeout> | null = null
  let rejectPromise: ((reason: unknown) => void) | null = null

  function finish(apply: () => void): void {
    if (settled) return
    settled = true
    if (timer !== null) clearTimeout(timer)
    apply()
  }

  const promise = new Promise<T>((resolve, reject) => {
    rejectPromise = reject
    timer = setTimeout(() => {
      finish(() => {
        controller.abort()
        reject(
          new ApiError(
            'NETWORK',
            `timed out after ${ms} ms — the backend did not answer /health`,
            [],
            0,
          ),
        )
      })
    }, ms)

    operation(controller.signal).then(
      (value) => finish(() => resolve(value)),
      (error: unknown) => finish(() => reject(error)),
    )
  })

  return {
    promise,
    cancel: () => {
      finish(() =>
        rejectPromise?.(
          new ApiError('NETWORK', 'the health check was cancelled', [], 0),
        ),
      )
      controller.abort()
    },
  }
}

// --- Failure classification --------------------------------------------------

/**
 * True only for the client-side `NETWORK` envelope, i.e. the request never
 * reached the API (`api/client.ts` gives every transport failure that code).
 * A `500` or a validation error is NOT "backend down" — the API answered, and
 * those errors stay on the page they belong to.
 */
export function isBackendDown(error: unknown): boolean {
  return error instanceof ApiError && error.code === 'NETWORK'
}

// --- Read-only tab table -----------------------------------------------------

export type DemoPageId = 'network' | 'demand' | 'run' | 'plans'

export interface ReadonlyPage {
  id: DemoPageId
  label: string
  /** False only in live mode: the tab still renders, its actions are disabled. */
  readOnly: boolean
  /** Tooltip for this tab's mutating controls; empty in live mode. */
  note: string
}

/** The four project tabs, mirrors of `App.tsx`'s live tab list. */
const PAGES: ReadonlyArray<{ id: DemoPageId; label: string }> = [
  { id: 'network', label: 'Review intersection' },
  { id: 'demand', label: 'Traffic counts' },
  { id: 'run', label: 'Analysis results' },
  { id: 'plans', label: 'Traffic plan' },
]

/**
 * Which tabs render, and whether they are read-only, for a backend state.
 *
 * Every tab still renders in demo mode — network / demand / results / plans are
 * exactly what a visitor came to see (AGENTS.md §11) — but each is flagged
 * read-only with {@link READ_ONLY_TOOLTIP}, so no edit / upload / run control
 * can look clickable. In live mode nothing is flagged.
 */
export function readonlyPages(state: BackendState): ReadonlyPage[] {
  const readOnly = state !== 'live'
  return PAGES.map((page) => ({
    id: page.id,
    label: page.label,
    readOnly,
    note: readOnly ? READ_ONLY_TOOLTIP : '',
  }))
}

// --- Demo list cards ---------------------------------------------------------

/** One card of the demo project list (`/` while the backend is offline). */
export interface DemoCard {
  slug: string
  /** In-app link, `/demo/<slug>`; the slug is URL-encoded. */
  href: string
  title: string
  projectId: string
  status: ProjectStatus
  junctionId: string | null
  /** Raw ISO timestamp; the page formats it, this stays testable. */
  createdAt: string
}

/**
 * `/demo/index.json` as card data. A missing index (`null`) is an empty list,
 * never a crash; a blank slug or a duplicate folder is skipped so React keys
 * stay unique. The project's own `name` wins over the slug, but a nameless
 * entry still gets a card titled by its folder rather than disappearing.
 */
export function demoCards(index: DemoIndex | null | undefined): DemoCard[] {
  if (index === null || index === undefined) return []
  if (!Array.isArray(index.projects)) return []

  const seen = new Set<string>()
  const cards: DemoCard[] = []

  for (const entry of index.projects) {
    const slug = typeof entry?.slug === 'string' ? entry.slug.trim() : ''
    if (slug === '' || seen.has(slug)) continue
    seen.add(slug)

    const project = entry.project
    const name = typeof project?.name === 'string' ? project.name.trim() : ''
    const projectId =
      typeof project?.id === 'string' && project.id.trim() !== ''
        ? project.id
        : slug
    cards.push({
      slug,
      href: `/demo/${encodeURIComponent(slug)}`,
      title: name === '' ? slug : name,
      projectId,
      status: project?.status ?? 'new',
      junctionId: project?.junction_id ?? null,
      createdAt:
        typeof project?.created_at === 'string' ? project.created_at : '',
    })
  }

  return cards
}
