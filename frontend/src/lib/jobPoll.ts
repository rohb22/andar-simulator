/**
 * The job polling state machine (Task 4.6, pulled out of `RunPage` in 4.9).
 *
 * A run has exactly one lifecycle the UI must get right: poll `GET /jobs/{id}`
 * every 2 s while the job is `queued` or `running`, stop the moment it is
 * `done` or `failed` (no extra poll after the answer arrived), stop on the
 * first transport error so the page can say contact was lost, and stop when
 * the caller unmounts or when a bounded wait expires. None of that needs
 * React, so it lives here and is unit-tested with fake timers.
 *
 * The loop never decides what a job's result *means*: it hands every fetched
 * `Job` to `onUpdate` and returns the last one. `done`/`failed` rendering is
 * the page's job (`ResultsView` / the error box), and the API's numbers are
 * never recomputed here.
 */

import type { Job, JobStatus } from '../api/types'

/** The poll cadence required by Task 4.6: `GET /jobs/{id}` every 2 s. */
export const POLL_INTERVAL_MS = 2000

/**
 * Give up after 30 minutes of active polling. The backend caps optimizer
 * iterations and simulation length (AGENTS.md §11), so a job still running
 * after this long is not going to finish while the user waits; the page shows
 * the timeout as a lost-contact error rather than spinning forever.
 */
export const POLL_MAX_WAIT_MS = 30 * 60 * 1000

/** `queued` and `running` are the only states worth another poll. */
export function isJobActive(status: JobStatus | null | undefined): boolean {
  return status === 'queued' || status === 'running'
}

// --- Reconnect after leaving the page ---------------------------------------

const ACTIVE_JOB_PREFIX = 'andar.activeJob.'

/** Per-project storage key; one project has at most one active job. */
export function activeJobStorageKey(projectId: string): string {
  return `${ACTIVE_JOB_PREFIX}${projectId}`
}

/**
 * Remember the running job id for this project, so returning to Step 3 can
 * reconnect instead of showing a fresh "Find a better plan" button while the
 * backend is still working. Storage failures (private mode, quota) are ignored:
 * the job still runs, only the reconnect convenience is lost.
 */
export function storeActiveJobId(
  projectId: string,
  jobId: string,
  storage: Storage | null = typeof window === 'undefined'
    ? null
    : window.localStorage,
): void {
  try {
    storage?.setItem(activeJobStorageKey(projectId), jobId)
  } catch {
    // A blocked localStorage must never break starting a job.
  }
}

/** The remembered job id, or null when there is nothing to reconnect to. */
export function readActiveJobId(
  projectId: string,
  storage: Storage | null = typeof window === 'undefined'
    ? null
    : window.localStorage,
): string | null {
  try {
    const value = storage?.getItem(activeJobStorageKey(projectId))
    return value === null || value === undefined || value.trim() === ''
      ? null
      : value
  } catch {
    return null
  }
}

/** Forget the remembered job (done, failed, or unknown to the backend). */
export function clearActiveJobId(
  projectId: string,
  storage: Storage | null = typeof window === 'undefined'
    ? null
    : window.localStorage,
): void {
  try {
    storage?.removeItem(activeJobStorageKey(projectId))
  } catch {
    // Ignore: see storeActiveJobId.
  }
}

export interface PollJobOptions {
  /** Defaults to `POLL_INTERVAL_MS` (2 s). */
  intervalMs?: number
  /** Defaults to `POLL_MAX_WAIT_MS` (30 min). */
  maxWaitMs?: number
  /** Timer injection point; defaults to `setTimeout`. */
  sleep?: (ms: number) => Promise<void>
  /** Called with every fetched job, in arrival order. */
  onUpdate?: (job: Job) => void
  /** Caller-side stop (component unmounted, a new run started). */
  cancelled?: () => boolean
}

function defaultSleep(ms: number): Promise<void> {
  return new Promise((resolve) => {
    setTimeout(resolve, ms)
  })
}

/**
 * Poll job `jobId` until it reaches `done`/`failed`, the caller cancels, or
 * `maxWaitMs` elapses.
 *
 * Resolves with the last job seen (`null` when the caller cancelled before the
 * first GET). A rejected `getJob` rejects this promise unchanged (the page
 * shows its own "lost contact" note); we deliberately do not swallow it and
 * keep polling — an unreachable backend must be visible (AGENTS.md §14).
 */
export async function pollJob(
  jobId: string,
  getJob: (jobId: string) => Promise<Job>,
  options: PollJobOptions = {},
): Promise<Job | null> {
  const intervalMs = options.intervalMs ?? POLL_INTERVAL_MS
  const maxWaitMs = options.maxWaitMs ?? POLL_MAX_WAIT_MS
  const sleep = options.sleep ?? defaultSleep
  const cancelled = options.cancelled ?? (() => false)

  let job: Job | null = null
  let waitedMs = 0

  while (!cancelled() && waitedMs < maxWaitMs) {
    await sleep(intervalMs)
    waitedMs += intervalMs
    if (cancelled()) break

    job = await getJob(jobId)
    options.onUpdate?.(job)
    if (!isJobActive(job.status)) return job
  }

  if (job !== null && isJobActive(job.status) && !cancelled()) {
    throw new Error(
      `stopped polling job ${job.id} after ${waitedMs} ms: it is still ${job.status}`,
    )
  }

  return job
}
