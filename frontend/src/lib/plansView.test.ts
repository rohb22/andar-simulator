import { expect, it } from 'vitest'

import type {
  Assumption,
  Improvement,
  PlanOutput,
  Recommendation,
  TimingPlan,
} from '../api/types'
import {
  assumedLines,
  badgeLabel,
  comparedWithText,
  cycleChip,
  improvementRows,
  planCards,
  planWhyText,
  rotationClock,
  timingBadge,
  verdictBanner,
} from './plansView'

// Expected strings and order are written out by hand from docs/api.md,
// AGENTS.md §9 and the Task 4.7 text — not derived from a run of the code.

const PLAN: TimingPlan = {
  cycle_s: 45,
  yellow_s: 3,
  all_red_s: 1,
  cycle_source: 'webster',
  phases: [
    {
      name: 'Northbound',
      green_s: 21,
      left_turns: 'permitted',
      movements: [['201', '-202']],
    },
    {
      name: 'Eastbound',
      green_s: 16,
      left_turns: 'permitted',
      movements: [['202', '-203']],
    },
  ],
  min_green_s: 7,
  max_cycle_s: 240,
}

/** A minimal `PlanOutput`: only the fields these helpers read are meaningful. */
function planFor(
  period_id: string,
  window: string,
  overrides: Partial<PlanOutput> = {},
): PlanOutput {
  return {
    period_id,
    period_label: period_id,
    window,
    kind: 'signalized',
    plan: PLAN,
    text: `Intersection: Fixture\nPeriod: ${window} (${period_id})`,
    before: {} as PlanOutput['before'],
    after: {} as PlanOutput['after'],
    improvement: {
      delay_delta_s: 0,
      queue_delta_veh: 0,
      throughput_delta_vph: 0,
    },
    validation: { status: 'no_data', level: 'turn', pct_under_5: 0, pairs: [] },
    demand_basis: 'observed (full)',
    assumptions: [],
    objective: 'min w1*avg_delay + w2*avg_queue - w3*throughput',
    weights: { w1: 1, w2: 1, w3: 0.05 },
    generated_at: '2026-12-07T00:00:00Z',
    ...overrides,
  }
}

// --- planCards ---------------------------------------------------------------

it('orders the cards by time of day: AM peak -> midday -> PM peak -> night', () => {
  const cards = planCards([
    planFor('night', '22:00-06:00'),
    planFor('midday', '11:00-14:00'),
    planFor('am_peak', '07:00-09:00'),
    planFor('pm_peak', '17:00-19:00'),
  ])
  expect(cards.map((plan) => plan.period_id)).toEqual([
    'am_peak',
    'midday',
    'pm_peak',
    'night',
  ])
})

it('keeps the API order for equal windows and puts an unparseable window last', () => {
  const cards = planCards([
    planFor('odd', 'not a window'),
    planFor('second', '07:00-09:00'),
    planFor('first', '07:00-09:00'),
  ])
  expect(cards.map((plan) => plan.period_id)).toEqual([
    'second',
    'first',
    'odd',
  ])
})

it('returns no cards for no plans', () => {
  expect(planCards([])).toEqual([])
})

// --- rotationClock -----------------------------------------------------------

it('prints hand-computed clock times for each move from a 07:00 start', () => {
  expect(
    rotationClock('07:00-09:00', [{ green_s: 13 }, { green_s: 16 }], 4),
  ).toEqual([
    { start: '07:00:00', end: '07:00:13' },
    { start: '07:00:17', end: '07:00:33' },
  ])
})

it('starts a 22:00-06:00 window at 22:00 and keeps counting', () => {
  expect(
    rotationClock('22:00-06:00', [{ green_s: 40 }, { green_s: 30 }], 5),
  ).toEqual([
    { start: '22:00:00', end: '22:00:40' },
    { start: '22:00:45', end: '22:01:15' },
  ])
})

it('wraps clock labels at midnight for a late window', () => {
  expect(rotationClock('23:59-06:00', [{ green_s: 120 }], 5)).toEqual([
    { start: '23:59:00', end: '00:01:00' },
  ])
})

it('returns no clock times for an unreadable window', () => {
  expect(rotationClock('not a window', [{ green_s: 30 }], 4)).toBeNull()
})

// --- badgeLabel --------------------------------------------------------------

it('labels a signalized plan and an enforcer plan', () => {
  expect(badgeLabel('signalized')).toBe('signalized')
  expect(badgeLabel('enforcer')).toBe('enforcer')
})

// --- cycleChip ---------------------------------------------------------------

it('says exactly operator-set and highlights it when a human fixed the cycle', () => {
  expect(cycleChip({ cycle_source: 'operator' })).toEqual({
    className: 'badge warning',
    text: 'operator-set',
  })
})

it('labels a Webster cycle plainly, never as operator-set', () => {
  const chip = cycleChip({ cycle_source: 'webster' })
  expect(chip.text).toBe('webster')
  expect(chip.className).not.toContain('warning')
  expect(chip.text).not.toContain('operator-set')
})

// --- timingBadge -------------------------------------------------------------

it('says the plan is optimal when no operator clamp binds', () => {
  expect(
    timingBadge({
      min_hold_s: 10,
      max_cycle_s: 240,
      fixed_cycle_s: null,
      binding: [],
    }),
  ).toEqual({ className: 'badge muted', text: 'Optimal for these counts' })
})

it('names the minimum hold, a fixed cycle and the maximum cycle', () => {
  expect(
    timingBadge({
      min_hold_s: 20,
      max_cycle_s: 240,
      fixed_cycle_s: null,
      binding: ['min_hold'],
    })?.text,
  ).toBe('Minimum hold 20 s applied')

  expect(
    timingBadge({
      min_hold_s: 10,
      max_cycle_s: 240,
      fixed_cycle_s: 180,
      binding: ['fixed_cycle'],
    })?.text,
  ).toBe('Fixed cycle 180 s')

  expect(
    timingBadge({
      min_hold_s: 10,
      max_cycle_s: 240,
      fixed_cycle_s: null,
      binding: ['max_cycle'],
    })?.text,
  ).toBe('Maximum cycle 240 s applied')
})

it('shows no badge for a stored result with no constraints', () => {
  expect(timingBadge(undefined)).toBeNull()
})

// --- verdictBanner -----------------------------------------------------------

it('maps apply_rotation to a green banner and keeps the backend sentence verbatim', () => {
  const recommendation: Recommendation = {
    kind: 'apply_rotation',
    text: 'Use this rotation. Expected average delay: 38 -> 24 seconds (simulated).',
  }
  expect(verdictBanner(recommendation)).toEqual({
    className: 'verdict-banner verdict-apply',
    label: 'Recommended',
    text: recommendation.text,
  })
})

it('maps keep_current to an amber "Not recommended" banner', () => {
  const recommendation: Recommendation = {
    kind: 'keep_current',
    text: 'Not recommended here — the current control performs better at these volumes. Keep the current arrangement.',
  }
  expect(verdictBanner(recommendation)).toEqual({
    className: 'verdict-banner verdict-keep',
    label: 'Not recommended',
    text: recommendation.text,
  })
})

it('maps not_feasible to a red explanation banner', () => {
  const recommendation: Recommendation = {
    kind: 'not_feasible',
    text: 'This junction cannot be run one direction at a time at these volumes: total Y = 1.34 (Surasak Road 0.81, Sathon Road 0.53). Options: add a lane on Surasak Road, divert some traffic, or keep the current control.',
  }
  expect(verdictBanner(recommendation)).toEqual({
    className: 'verdict-banner verdict-not-feasible',
    label: 'Cannot run one direction at a time',
    text: recommendation.text,
  })
})

it('shows no banner for a stored result with no recommendation', () => {
  expect(verdictBanner(undefined)).toBeNull()
})

// --- planWhyText -------------------------------------------------------------

it('passes the backend Why sentence through verbatim', () => {
  const text = [
    'Intersection: Fixture crossing',
    'Period: 07:00-09:00 (AM Peak)',
    '  Phase 1: Hold Northbound 26 seconds (all turns allowed)',
    '  Cycle: 96 seconds + 4 seconds clearance per change',
    '  Why: Minimum hold 20 s applied — the cycle grew to fit it.',
    'Expected: avg delay 38s -> 24s (simulated)',
  ].join('\n')

  expect(planWhyText(text)).toBe(
    'Why: Minimum hold 20 s applied — the cycle grew to fit it.',
  )
})

it('returns no Why sentence for a plan text without one', () => {
  expect(planWhyText('Intersection: Fixture\nPeriod: 07:00-09:00 (AM Peak)')).toBeNull()
})

// --- assumedLines ------------------------------------------------------------

const ASSUMPTIONS: Assumption[] = [
  {
    kind: 'turn_split',
    detail: 'no turn breakdown in the counts',
    editable: true,
    values: { T: 0.7, R: 0.15, L: 0.15 },
  },
  {
    kind: 'class_mix',
    detail: 'all vehicles counted as cars',
    editable: false,
    values: null,
  },
]

it('prefixes every assumption line with ASSUMED', () => {
  expect(assumedLines(ASSUMPTIONS)).toEqual([
    'ASSUMED — turn_split: no turn breakdown in the counts',
    'ASSUMED — class_mix: all vehicles counted as cars',
  ])
})

it('returns no assumed lines when the demand needed none', () => {
  expect(assumedLines([])).toEqual([])
})

// --- improvementRows ---------------------------------------------------------

it('shows the API improvement deltas signed, without recomputing them', () => {
  const improvement: Improvement = {
    delay_delta_s: -12.3456,
    queue_delta_veh: 0.5,
    throughput_delta_vph: 45,
  }
  expect(improvementRows(improvement)).toEqual([
    { label: 'delay', value: '-12.35 s' },
    { label: 'queue', value: '+0.5 veh' },
    { label: 'throughput', value: '+45 vph' },
  ])
})

it('prints a zero delta as a plain zero', () => {
  expect(
    improvementRows({
      delay_delta_s: 0,
      queue_delta_veh: -0,
      throughput_delta_vph: 0,
    }).map((row) => row.value),
  ).toEqual(['0 s', '0 veh', '0 vph'])
})

// --- comparedWithText --------------------------------------------------------

it('names the comparison baseline with the backend description verbatim', () => {
  expect(
    comparedWithText({
      mode: 'unregulated',
      description: 'unregulated junction (no signal or officer)',
      cycle_s: null,
      phases: [],
    }),
  ).toBe('Compared with: unregulated junction (no signal or officer)')

  expect(
    comparedWithText({
      mode: 'entered',
      description: 'your entered current plan (cycle 78 s — Northbound 40 s)',
      cycle_s: 78,
      phases: [{ name: 'Northbound', green_s: 40 }],
    }),
  ).toBe('Compared with: your entered current plan (cycle 78 s — Northbound 40 s)')
})

it('shows no compared line for a stored result without a baseline', () => {
  expect(comparedWithText(undefined)).toBeNull()
  expect(
    comparedWithText({
      mode: 'imported',
      description: '   ',
      cycle_s: null,
      phases: [],
    }),
  ).toBeNull()
})
