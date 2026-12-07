/**
 * Tests for the demo-mode pure logic (Task 4.8). Expected values are written
 * from the task text and AGENTS.md §11, not derived from a run of the code:
 *
 * - the health probe must give up (and abort) at the deadline;
 * - only the client-side NETWORK code counts as "backend down";
 * - demo mode keeps all four tabs but flags them read-only with one tooltip;
 * - a missing index is an empty list, a malformed entry never crashes.
 */

import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '../api/client'
import type { DemoIndex } from '../api/demo'
import {
  demoCards,
  isBackendDown,
  READ_ONLY_BANNER,
  READ_ONLY_TOOLTIP,
  readonlyPages,
  withTimeout,
} from './demoMode'

afterEach(() => {
  vi.useRealTimers()
})

// --- withTimeout -------------------------------------------------------------

describe('withTimeout', () => {
  it('resolves with the operation value when it answers in time', async () => {
    const task = withTimeout(3000, async () => 'pong')
    await expect(task.promise).resolves.toBe('pong')
  })

  it('rejects with a NETWORK error and aborts the signal at the deadline', async () => {
    vi.useFakeTimers()
    let seen: AbortSignal | null = null
    const task = withTimeout(3000, (signal) => {
      seen = signal
      return new Promise<string>(() => {
        // Never settles: the timer is the only way out.
      })
    })

    const assertion = expect(task.promise).rejects.toThrow(
      'timed out after 3000 ms',
    )
    await vi.advanceTimersByTimeAsync(3000)
    await assertion

    expect(seen).not.toBeNull()
    expect(seen!.aborted).toBe(true)
  })

  it('passes a transport failure straight through without waiting', async () => {
    const failure = new ApiError('NETWORK', 'cannot reach the backend')
    const task = withTimeout(3000, async () => {
      throw failure
    })
    await expect(task.promise).rejects.toBe(failure)
  })

  it('cancel() rejects and aborts before the deadline', async () => {
    vi.useFakeTimers()
    let seen: AbortSignal | null = null
    const task = withTimeout(3000, (signal) => {
      seen = signal
      return new Promise<never>(() => {})
    })

    const assertion = expect(task.promise).rejects.toThrow(
      'the health check was cancelled',
    )
    task.cancel()
    await assertion
    expect(seen!.aborted).toBe(true)

    // Advancing past the deadline must not reject a second time / throw.
    await vi.advanceTimersByTimeAsync(5000)
  })
})

// --- isBackendDown -----------------------------------------------------------

describe('isBackendDown', () => {
  it('is true for the client-side NETWORK ApiError', () => {
    expect(isBackendDown(new ApiError('NETWORK', 'cannot reach the backend'))).toBe(
      true,
    )
  })

  it('is false when the API answered, even with an error', () => {
    expect(isBackendDown(new ApiError('INTERNAL', 'boom', [], 500))).toBe(false)
    expect(isBackendDown(new ApiError('NOT_FOUND', 'missing', [], 404))).toBe(
      false,
    )
  })

  it('is false for a plain Error or a non-error', () => {
    expect(isBackendDown(new Error('NETWORK'))).toBe(false)
    expect(isBackendDown({ code: 'NETWORK' })).toBe(false)
    expect(isBackendDown(null)).toBe(false)
    expect(isBackendDown(undefined)).toBe(false)
  })
})

// --- readonlyPages -----------------------------------------------------------

describe('readonlyPages', () => {
  it('lists the four project tabs in order', () => {
    expect(readonlyPages('live').map((page) => page.id)).toEqual([
      'network',
      'demand',
      'run',
      'plans',
    ])
    expect(readonlyPages('offline').map((page) => page.label)).toEqual([
      'Review intersection',
      'Traffic counts',
      'Analysis results',
      'Traffic plan',
    ])
  })

  it('flags nothing read-only while the backend is live', () => {
    for (const page of readonlyPages('live')) {
      expect(page.readOnly).toBe(false)
      expect(page.note).toBe('')
    }
  })

  it('renders every tab read-only with the demo tooltip when offline or checking', () => {
    for (const state of ['offline', 'checking'] as const) {
      const pages = readonlyPages(state)
      expect(pages).toHaveLength(4)
      for (const page of pages) {
        expect(page.readOnly).toBe(true)
        expect(page.note).toBe(READ_ONLY_TOOLTIP)
      }
    }
  })

  it('keeps the exact banner and tooltip wording', () => {
    expect(READ_ONLY_BANNER).toBe('Backend offline — demo mode (read-only)')
    expect(READ_ONLY_TOOLTIP).toBe('demo mode — backend offline')
  })
})

// --- demoCards ---------------------------------------------------------------

const INDEX: DemoIndex = {
  projects: [
    {
      slug: 'muntinlupa-crossing',
      project: {
        id: 'p_00000001',
        name: 'Muntinlupa Crossing',
        source: 'bbox',
        created_at: '2026-12-07T03:54:40+00:00',
        junction_id: 'J1',
        status: 'demand_ready',
      },
    },
    {
      slug: 'alabang-trial',
      project: {
        id: 'p_00000002',
        name: '  Alabang Trial  ',
        source: 'osm_file',
        created_at: '2026-12-08T00:00:00+00:00',
        junction_id: null,
        status: 'network_ready',
      },
    },
  ],
}

describe('demoCards', () => {
  it('turns the index into linked, read-only card data', () => {
    const cards = demoCards(INDEX)
    expect(cards).toHaveLength(2)
    expect(cards[0]).toEqual({
      slug: 'muntinlupa-crossing',
      href: '/demo/muntinlupa-crossing',
      title: 'Muntinlupa Crossing',
      projectId: 'p_00000001',
      status: 'demand_ready',
      junctionId: 'J1',
      createdAt: '2026-12-07T03:54:40+00:00',
    })
    // Surrounding whitespace in a name is trimmed for display.
    expect(cards[1].title).toBe('Alabang Trial')
    expect(cards[1].junctionId).toBeNull()
  })

  it('is an empty list when the demo index is missing', () => {
    expect(demoCards(null)).toEqual([])
    expect(demoCards(undefined)).toEqual([])
  })

  it('skips blank and duplicate slugs so keys stay unique', () => {
    const cards = demoCards({
      projects: [
        INDEX.projects[0],
        INDEX.projects[0],
        {
          slug: '   ',
          project: {
            id: 'p_blank',
            name: 'Blank slug',
            source: 'bbox',
            created_at: '',
            junction_id: null,
            status: 'new',
          },
        },
      ],
    })
    expect(cards.map((card) => card.slug)).toEqual(['muntinlupa-crossing'])
  })

  it('titles a nameless entry by its folder instead of dropping it', () => {
    const cards = demoCards({
      projects: [
        {
          slug: 'unnamed-demo',
          project: {
            id: '',
            name: '   ',
            source: 'bbox',
            created_at: '',
            junction_id: null,
            status: 'new',
          },
        },
      ],
    })
    expect(cards).toHaveLength(1)
    expect(cards[0].title).toBe('unnamed-demo')
    expect(cards[0].projectId).toBe('unnamed-demo')
  })
})
