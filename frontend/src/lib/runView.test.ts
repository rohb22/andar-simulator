import { expect, it } from 'vitest'

import type {
  DemandSummary,
  GehReport,
  Metrics,
  TimingPlan,
} from '../api/types'
import {
  BASELINE_OPTIONS,
  CLEARANCE_PER_CHANGE_S,
  barData,
  candidateRows,
  cycleLine,
  enteredCycleSeconds,
  gehBadge,
  metricsRows,
  optimizeRequest,
  parseBaselineInput,
  parseCycleInput,
  parseMinHoldInput,
  periodOptions,
  type MetricSide,
} from './runView'

// Expected strings and numbers are written out by hand from docs/api.md,
// AGENTS.md §9/§10 and the task text — not derived from a run of the code.

// --- periodOptions -----------------------------------------------------------

const DEMAND: DemandSummary = {
  valid: true,
  errors: [],
  intersection_id: 'fixture-crossing',
  format: 'full',
  classes_present: ['car'],
  assumptions: [],
  notes: [],
  periods: [
    {
      id: 'am_peak',
      label: 'AM Peak',
      window: '07:00-09:00',
      status: 'complete',
      total_vehicles: 1680,
      covered_minutes: 120,
      assumed_zero: [],
    },
    {
      id: 'midday',
      label: 'Midday',
      window: '11:00-14:00',
      status: 'no_data',
      total_vehicles: 0,
      covered_minutes: 0,
      assumed_zero: [],
    },
  ],
}

it('offers complete periods and disables no_data ones with the reason', () => {
  const options = periodOptions(DEMAND)
  expect(options).toHaveLength(2)

  const [complete, noData] = options
  expect(complete).toMatchObject({
    id: 'am_peak',
    label: 'AM Peak',
    window: '07:00-09:00',
    totalVehicles: 1680,
    selectable: true,
    reason: null,
    chipClassName: 'chip chip-complete',
    chipText: 'complete',
  })
  expect(noData).toMatchObject({
    id: 'midday',
    selectable: false,
    chipClassName: 'chip chip-no-data',
    chipText: 'no_data',
  })
  expect(noData.reason).toBe(
    'no_data: provide data — the optimizer will not invent it',
  )
})

it('returns no period rows when no demand is stored', () => {
  expect(periodOptions(null)).toEqual([])
})

// --- parseCycleInput ---------------------------------------------------------

it('treats a blank cycle as Webster choosing', () => {
  expect(parseCycleInput('')).toEqual({ value: null, error: null })
  expect(parseCycleInput('   ')).toEqual({ value: null, error: null })
})

it('sends a whole positive cycle and rejects malformed input', () => {
  expect(parseCycleInput('180')).toEqual({ value: 180, error: null })
  expect(parseCycleInput(' 90 ')).toEqual({ value: 90, error: null })
  expect(parseCycleInput('abc').value).toBeNull()
  expect(parseCycleInput('12.5').error).toBe(
    'cycle must be a whole number of seconds',
  )
  expect(parseCycleInput('0').error).toBe('cycle must be greater than 0 s')
  expect(parseCycleInput('-5').error).toBe('cycle must be greater than 0 s')
})

// --- parseMinHoldInput -------------------------------------------------------

it('accepts a hold inside 7..40 s and a blank default', () => {
  expect(parseMinHoldInput('')).toEqual({ value: null, error: null })
  expect(parseMinHoldInput('10')).toEqual({ value: 10, error: null })
  expect(parseMinHoldInput(' 40 ')).toEqual({ value: 40, error: null })
  expect(parseMinHoldInput('7')).toEqual({ value: 7, error: null })
})

it('refuses a hold outside the field range instead of clamping it', () => {
  expect(parseMinHoldInput('6').error).toBe(
    'minimum hold must be between 7 and 40 seconds',
  )
  expect(parseMinHoldInput('41').error).toBe(
    'minimum hold must be between 7 and 40 seconds',
  )
  expect(parseMinHoldInput('abc').error).toBe(
    'minimum hold must be a number of seconds',
  )
  expect(parseMinHoldInput('12.5').error).toBe(
    'minimum hold must be a whole number of seconds',
  )
})

// --- optimizeRequest ---------------------------------------------------------

it('sends the minimum hold and the fixed cycle on optimize', () => {
  expect(
    optimizeRequest(
      'am_peak',
      { value: 180, error: null },
      { value: 20, error: null },
    ),
  ).toEqual({
    periods: ['am_peak'],
    min_hold_s: 20,
    period_cycles: { am_peak: 180 },
  })
})

it('omits blank inputs so the backend defaults apply', () => {
  expect(
    optimizeRequest(
      'am_peak',
      { value: null, error: null },
      { value: null, error: null },
    ),
  ).toEqual({ periods: ['am_peak'] })
})

it('sends every period with complete counts and one shared fixed cycle', () => {
  expect(
    optimizeRequest(
      ['am_peak', 'midday', 'pm_peak', 'night'],
      { value: 120, error: null },
      { value: 15, error: null },
    ),
  ).toEqual({
    periods: ['am_peak', 'midday', 'pm_peak', 'night'],
    min_hold_s: 15,
    period_cycles: {
      am_peak: 120,
      midday: 120,
      pm_peak: 120,
      night: 120,
    },
  })
})

it('never sends a cycle map when there is no period to analyze', () => {
  expect(
    optimizeRequest(
      [],
      { value: 120, error: null },
      { value: null, error: null },
    ),
  ).toEqual({ periods: [] })
})

// --- barData -----------------------------------------------------------------

it('builds the three before/after series with the reported seed spread', () => {
  const before: MetricSide = {
    avg_delay_s: 11.1,
    avg_queue_veh: 0.14,
    throughput_vph: 822.67,
    score_std: 2.5,
  }
  const after: MetricSide = {
    avg_delay_s: 17.37,
    avg_queue_veh: 0.37,
    throughput_vph: 822,
    score_std: 1.5,
  }

  const bars = barData(before, after)
  expect(bars.map((bar) => `${bar.metric} (${bar.unit})`)).toEqual([
    'avg delay (s)',
    'avg queue (veh)',
    'throughput (vph)',
  ])

  // 11.1 ± 2.5 and 17.37 ± 1.5, by hand.
  expect(bars[0].before).toBe(11.1)
  expect(bars[0].after).toBe(17.37)
  expect(bars[0].before_range).toEqual([8.6, 13.6])
  expect(bars[0].after_range).toEqual([15.87, 18.87])
  expect(bars[1].before_range).toEqual([-2.36, 2.64])
  expect(bars[2].before_range).toEqual([820.17, 825.17])
  expect(bars[2].after_range).toEqual([820.5, 823.5])
})

it('draws no error bar when the result reports no score_std', () => {
  const bars = barData(
    { avg_delay_s: 11, avg_queue_veh: 0.1, throughput_vph: 800 },
    { avg_delay_s: 12, avg_queue_veh: 0.2, throughput_vph: 805 },
  )
  expect(bars[0].before_range).toBeNull()
  expect(bars[0].after_range).toBeNull()
})

// --- gehBadge ----------------------------------------------------------------

function report(
  status: GehReport['status'],
  level: GehReport['level'],
): GehReport {
  return { status, level, pct_under_5: 100, pairs: [] }
}

it('badges a match green and names the level it was computed at', () => {
  expect(gehBadge(report('matches', 'turn'))).toEqual({
    className: 'chip chip-complete',
    label: 'matches — turn level',
    detail: '100% of pairs below GEH 5',
  })
})

it('badges a mismatch red with its level', () => {
  const badge = gehBadge({ ...report('does_not_match', 'approach'), pct_under_5: 62.5 })
  expect(badge.className).toBe('chip chip-mismatch')
  expect(badge.label).toBe('does not match — approach level')
  expect(badge.detail).toBe('62.5% of pairs below GEH 5')
})

it('badges missing validation grey, never green', () => {
  expect(gehBadge(report('no_data', 'intersection'))).toEqual({
    className: 'chip chip-grey',
    label: 'no data — intersection level',
    detail: 'no observed counts to validate against',
  })
})

// --- cycleLine ---------------------------------------------------------------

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

it('says operator-set — split by demand when a human fixed the cycle', () => {
  const line = cycleLine({ ...PLAN, cycle_s: 180, cycle_source: 'operator' })
  expect(line).toBe(
    'Cycle 180 s — operator-set — split by demand (yellow 3 s, all-red 1 s)',
  )
})

it('labels a Webster cycle as Webster’s choice, not operator-set', () => {
  const line = cycleLine(PLAN)
  expect(line).toBe(
    'Cycle 45 s — chosen by Webster from demand (yellow 3 s, all-red 1 s)',
  )
  expect(line).not.toContain('operator-set')
})

// --- metricsRows -------------------------------------------------------------

const METRICS: Metrics = {
  avg_delay_s: 11.097960417011157,
  avg_delay_per_approach: { N: 10.5, E: 12 },
  avg_queue_veh: 0.1446179894179891,
  max_queue_veh: 12.295238095238096,
  queue_per_approach: { N: 1.2, E: 0.4 },
  throughput_vph: 822.6666666666666,
  inserted: 493,
  completed: 411.3333333333333,
  teleports: 0,
  collisions: 0,
  warmup_s: 600,
  eval_s: 900,
  seeds: [1541, 1542],
  score: 30.5,
  weights: { w1: 1, w2: 1, w3: 0.05 },
  score_std: 2.5,
}

it('renders the metric rows in the fixed reading order', () => {
  expect(metricsRows(METRICS).map((row) => row.label)).toEqual([
    'avg delay (s)',
    'avg queue (veh)',
    'max queue (veh)',
    'throughput (vph)',
    'inserted (veh)',
    'completed (veh)',
    'teleports',
    'collisions',
    'warm-up (s)',
    'evaluated (s)',
    'seeds',
    'score',
    'score std (seeds)',
    'weights',
  ])
})

it('formats the values from the API without recomputing them', () => {
  const values = metricsRows(METRICS).map((row) => row.value)
  expect(values).toEqual([
    '11.1',
    '0.14',
    '12.3',
    '822.67',
    '493',
    '411.33',
    '0',
    '0',
    '600',
    '900',
    '1541, 1542',
    '30.5',
    '2.5',
    'w1=1, w2=1, w3=0.05',
  ])
})

it('omits fields a partial before/after summary does not carry', () => {
  const rows = metricsRows({ avg_delay_s: 3, throughput_vph: 100 })
  expect(rows).toEqual([
    { label: 'avg delay (s)', value: '3' },
    { label: 'throughput (vph)', value: '100' },
  ])
})

// --- candidateRows -----------------------------------------------------------

it('ranks the candidate table best-first with its plan and scores', () => {
  const rows = candidateRows([
    {
      plan: { ...PLAN },
      score_mean: 10.123,
      score_std: 0.456,
    },
    {
      plan: { ...PLAN, cycle_s: 90 },
      score_mean: 12,
      score_std: 0,
    },
  ])
  expect(rows).toEqual([
    {
      rank: 1,
      cycleS: 45,
      phaseGreens: 'Northbound 21 · Eastbound 16',
      scoreMean: '10.12',
      scoreStd: '0.46',
    },
    {
      rank: 2,
      cycleS: 90,
      phaseGreens: 'Northbound 21 · Eastbound 16',
      scoreMean: '12',
      scoreStd: '0',
    },
  ])
  expect(candidateRows(undefined)).toEqual([])
})

// --- Comparison baseline -----------------------------------------------------

it('offers the three current-arrangement choices in product wording', () => {
  expect(BASELINE_OPTIONS.map((option) => option.label)).toEqual([
    'Unregulated (default — no signal or officer)',
    'As imported with the map',
    'Enter current timing…',
  ])
  expect(BASELINE_OPTIONS.map((option) => option.value)).toEqual([
    'unregulated',
    'imported',
    'entered',
  ])
})

it('omits the baseline field for the default so the server default applies', () => {
  expect(parseBaselineInput({ mode: 'unregulated', greens: [] }, 4)).toEqual({
    request: null,
    error: null,
  })
  expect(
    optimizeRequest(
      'am_peak',
      { value: null, error: null },
      { value: null, error: null },
      null,
    ),
  ).toEqual({ periods: ['am_peak'] })
})

it('sends only the mode for the imported arrangement', () => {
  expect(parseBaselineInput({ mode: 'imported', greens: [] }, 4)).toEqual({
    request: { mode: 'imported' },
    error: null,
  })
  expect(
    optimizeRequest(
      'am_peak',
      { value: null, error: null },
      { value: null, error: null },
      { mode: 'imported' },
    ),
  ).toEqual({ periods: ['am_peak'], baseline: { mode: 'imported' } })
})

it('sends one whole positive green per derived phase for entered timings', () => {
  expect(
    parseBaselineInput({ mode: 'entered', greens: ['40', ' 30 ', '20', '10'] }, 4),
  ).toEqual({
    request: { mode: 'entered', greens: [40, 30, 20, 10] },
    error: null,
  })
  expect(
    optimizeRequest(
      'am_peak',
      { value: null, error: null },
      { value: null, error: null },
      { mode: 'entered', greens: [40, 30, 20, 10] },
    ),
  ).toEqual({
    periods: ['am_peak'],
    baseline: { mode: 'entered', greens: [40, 30, 20, 10] },
  })
})

it('refuses entered timings that are incomplete or not positive', () => {
  expect(
    parseBaselineInput({ mode: 'entered', greens: ['40', '30'] }, 4).error,
  ).toBe('enter one green for each of the 4 phases')
  expect(
    parseBaselineInput({ mode: 'entered', greens: ['40', '', '20', '10'] }, 4).error,
  ).toBe('enter the current green for phase 2 in seconds')
  expect(
    parseBaselineInput({ mode: 'entered', greens: ['40', '0', '20', '10'] }, 4).error,
  ).toBe(
    'the current green for phase 2 must be a whole number of seconds greater than 0',
  )
  expect(
    parseBaselineInput({ mode: 'entered', greens: ['40', '12.5', '20', '10'] }, 4)
      .error,
  ).toBe(
    'the current green for phase 2 must be a whole number of seconds greater than 0',
  )
  expect(parseBaselineInput({ mode: 'entered', greens: [] }, 0).error).toBe(
    'there are no phases to enter timing for yet — open the phase plan once it has loaded',
  )
})

it('computes the entered cycle as greens plus one clearance per change', () => {
  expect(CLEARANCE_PER_CHANGE_S).toBe(4)
  expect(enteredCycleSeconds(['40', '30'])).toBe(78)
  expect(enteredCycleSeconds(['10', '10', '10', '10'])).toBe(56)
  expect(enteredCycleSeconds([])).toBeNull()
  expect(enteredCycleSeconds(['40', ''])).toBeNull()
})
