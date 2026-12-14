import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import type { Job } from '../api/types'
import {
  POLL_INTERVAL_MS,
  activeJobStorageKey,
  clearActiveJobId,
  isJobActive,
  pollJob,
  readActiveJobId,
  storeActiveJobId,
} from './jobPoll'

// The polling state machine, driven by fake timers: no real waiting, no React,
// no DOM. Each job below is a hand-written API body, not produced by the code.

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
})

const JOB_ID = 'j_462efdf1'

function memoryStorage(): Storage {
  const values = new Map<string, string>()
  return {
    get length() {
      return values.size
    },
    clear: () => values.clear(),
    getItem: (key: string) => values.get(key) ?? null,
    key: (index: number) => [...values.keys()][index] ?? null,
    removeItem: (key: string) => {
      values.delete(key)
    },
    setItem: (key: string, value: string) => {
      values.set(key, value)
    },
  }
}

it('remembers one running job per project for reconnecting', () => {
  const storage = memoryStorage()

  expect(readActiveJobId('p_1', storage)).toBeNull()
  storeActiveJobId('p_1', 'j_1', storage)
  storeActiveJobId('p_2', 'j_2', storage)
  expect(readActiveJobId('p_1', storage)).toBe('j_1')
  expect(readActiveJobId('p_2', storage)).toBe('j_2')
  expect(storage.getItem(activeJobStorageKey('p_1'))).toBe('j_1')

  clearActiveJobId('p_1', storage)
  expect(readActiveJobId('p_1', storage)).toBeNull()
  expect(readActiveJobId('p_2', storage)).toBe('j_2')
})

function makeJob(overrides: Partial<Job> = {}): Job {
  return {
    id: JOB_ID,
    kind: 'optimize',
    project_id: 'p_e66002da',
    status: 'queued',
    progress: 0,
    step: null,
    error: null,
    result: null,
    created_at: '2026-12-07T04:46:22Z',
    updated_at: '2026-12-07T04:46:22Z',
    ...overrides,
  }
}

it('polls queued → running (step text changes) → done and stops without extra polls', async () => {
  const queued = makeJob({ status: 'queued', progress: 0 })
  const running1 = makeJob({
    status: 'running',
    progress: 10,
    step: 'building demand flows',
  })
  const running2 = makeJob({
    status: 'running',
    progress: 55,
    step: 'evaluating candidate 12/40',
  })
  const done = makeJob({ status: 'done', progress: 100, step: 'done' })

  const responses: Job[] = [queued, running1, running2, done]
  const getJob = vi.fn(async (_jobId: string) => responses.shift() as Job)
  const updates: Job[] = []

  const pending = pollJob(JOB_ID, getJob, {
    onUpdate: (job) => updates.push(job),
  })

  // The first GET happens after one interval, not immediately.
  await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS - 1)
  expect(getJob).not.toHaveBeenCalled()

  await vi.advanceTimersByTimeAsync(1)
  expect(getJob).toHaveBeenCalledTimes(1)
  expect(getJob).toHaveBeenNthCalledWith(1, JOB_ID)
  expect(updates.map((job) => job.status)).toEqual(['queued'])

  // Next poll: running, and the step text names the work.
  await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS)
  expect(updates.map((job) => job.status)).toEqual(['queued', 'running'])
  expect(updates[1].step).toBe('building demand flows')

  // Next poll: still running, but the step text moved on.
  await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS)
  expect(updates.map((job) => job.step)).toEqual([
    null,
    'building demand flows',
    'evaluating candidate 12/40',
  ])

  await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS)
  expect(updates.map((job) => job.status)).toEqual([
    'queued',
    'running',
    'running',
    'done',
  ])

  // `done` is terminal: ten more intervals issue no further GETs.
  await vi.advanceTimersByTimeAsync(10 * POLL_INTERVAL_MS)
  expect(getJob).toHaveBeenCalledTimes(4)

  await expect(pending).resolves.toMatchObject({ status: 'done', progress: 100 })
})

it('stops at a failed job and hands back the error envelope, with no extra poll', async () => {
  const failed = makeJob({
    status: 'failed',
    progress: 60,
    step: 'evaluating candidate 7/40',
    error: {
      error: {
        code: 'SUMO_FAILED',
        message: 'sumo exited with code 1',
        details: ['see the run log in data/projects/p_e66002da/runs/'],
      },
    },
  })

  const responses: Job[] = [failed]
  const getJob = vi.fn(async (_jobId: string) => responses.shift() as Job)
  const updates: Job[] = []

  const pending = pollJob(JOB_ID, getJob, {
    onUpdate: (job) => updates.push(job),
  })

  await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS)
  expect(updates).toHaveLength(1)

  const final = await pending
  expect(final?.status).toBe('failed')
  expect(final?.error?.error.code).toBe('SUMO_FAILED')
  expect(final?.error?.error.message).toBe('sumo exited with code 1')
  expect(final?.error?.error.details).toEqual([
    'see the run log in data/projects/p_e66002da/runs/',
  ])

  await vi.advanceTimersByTimeAsync(5 * POLL_INTERVAL_MS)
  expect(getJob).toHaveBeenCalledTimes(1)
})

it('rejects on a transport error after one poll, so the page can say contact was lost', async () => {
  const cause = new Error('Failed to fetch')
  const getJob = vi.fn(async (_jobId: string) => {
    throw cause
  })

  const pending = pollJob(JOB_ID, getJob)
  // Attach the rejection assertion before the timer fires, so the rejection is
  // never unhandled.
  const rejection = expect(pending).rejects.toBe(cause)

  await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS)
  await rejection
  expect(getJob).toHaveBeenCalledTimes(1)

  await vi.advanceTimersByTimeAsync(5 * POLL_INTERVAL_MS)
  expect(getJob).toHaveBeenCalledTimes(1)
})

it('stops before the next GET when the caller cancels (page unmounted)', async () => {
  const running = makeJob({
    status: 'running',
    progress: 20,
    step: 'running SUMO seed 1541',
  })
  const getJob = vi.fn(async (_jobId: string) => running)
  let cancelled = false

  const pending = pollJob(JOB_ID, getJob, { cancelled: () => cancelled })

  await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS)
  expect(getJob).toHaveBeenCalledTimes(1)

  cancelled = true
  await vi.advanceTimersByTimeAsync(5 * POLL_INTERVAL_MS)
  expect(getJob).toHaveBeenCalledTimes(1)

  await expect(pending).resolves.toMatchObject({ status: 'running' })
})

it('gives up after the bounded wait instead of polling forever', async () => {
  const running = makeJob({
    status: 'running',
    progress: 30,
    step: 'evaluating candidate 3/40',
  })
  const getJob = vi.fn(async (_jobId: string) => running)

  const pending = pollJob(JOB_ID, getJob, {
    maxWaitMs: 2 * POLL_INTERVAL_MS,
  })
  const rejection = expect(pending).rejects.toThrow(
    'stopped polling job j_462efdf1 after 4000 ms: it is still running',
  )

  await vi.advanceTimersByTimeAsync(2 * POLL_INTERVAL_MS)
  await rejection
  expect(getJob).toHaveBeenCalledTimes(2)
})

it('only treats queued and running as worth another poll', () => {
  expect(isJobActive(null)).toBe(false)
  expect(isJobActive('queued')).toBe(true)
  expect(isJobActive('running')).toBe(true)
  expect(isJobActive('done')).toBe(false)
  expect(isJobActive('failed')).toBe(false)
})
