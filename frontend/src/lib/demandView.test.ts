import { expect, it } from 'vitest'

import type { PeriodSummary } from '../api/types'
import {
  CSV_TEMPLATES,
} from '../api/templates'
import {
  APPROACH_TARGETS,
  DEFAULT_TURN_SPLIT,
  coveredLabel,
  csvApproachLabels,
  formatChip,
  formatLabel,
  mentionsApproachLabels,
  normalizeTurnSplit,
  notesLines,
  splitFromValues,
  templateFull,
  templateSimple,
  turnSplitWeights,
  windowMinutes,
} from './demandView'

// Expected strings are written out by hand from docs/api.md / AGENTS.md §7, not
// derived from a run of the implementation.

// --- normalizeTurnSplit ------------------------------------------------------

it('edit T to 80 and the other two rebalance to the remaining 20', () => {
  // 15/15 keep their ratio, so the remainder is split 10/10.
  expect(normalizeTurnSplit(80, 15, 15)).toEqual({ T: 80, R: 10, L: 10 })
  expect(normalizeTurnSplit(80, 15, 15).T).toBe(80)
})

it('keeps the edited turn exact when a different turn is edited', () => {
  const split = normalizeTurnSplit(70, 40, 15, 'R')
  expect(split.R).toBe(40)
  expect(split.T + split.R + split.L).toBeCloseTo(100, 6)
  // T and L keep their 70:15 ratio in the 60 that is left.
  expect(split.T).toBe(49)
  expect(split.L).toBe(11)
})

it('leaves a split that already sums to 100 alone', () => {
  expect(normalizeTurnSplit(70, 15, 15)).toEqual({ T: 70, R: 15, L: 15 })
})

it('keeps 100 exact and zeroes the others', () => {
  expect(normalizeTurnSplit(100, 15, 15)).toEqual({ T: 100, R: 0, L: 0 })
  expect(normalizeTurnSplit(100, 0, 0)).toEqual({ T: 100, R: 0, L: 0 })
})

it('guards the all-zero case with the assumed default, never NaN', () => {
  const split = normalizeTurnSplit(0, 0, 0)
  expect(split).toEqual(DEFAULT_TURN_SPLIT)
  expect(Number.isNaN(split.T)).toBe(false)
})

it('clamps negatives and out-of-range values instead of going over 100', () => {
  expect(normalizeTurnSplit(-10, 60, 60)).toEqual({ T: 0, R: 50, L: 50 })
  const split = normalizeTurnSplit(70, 900, -5)
  expect(split.T).toBe(70)
  expect(split.R).toBe(30)
  expect(split.L).toBe(0)
})

it('gives the whole remainder to the only non-zero other turn', () => {
  expect(normalizeTurnSplit(50, 0, 30)).toEqual({ T: 50, R: 0, L: 50 })
})

it('always sums to 100 for whole-percent inputs', () => {
  for (let t = 0; t <= 100; t += 5) {
    const split = normalizeTurnSplit(t, 15, 15)
    expect(split.T + split.R + split.L).toBe(100)
  }
})

it('seeds from the API fractions and falls back to the assumed default', () => {
  expect(splitFromValues({ T: 0.7, R: 0.15, L: 0.15 })).toEqual({
    T: 70,
    R: 15,
    L: 15,
  })
  expect(splitFromValues(null)).toEqual(DEFAULT_TURN_SPLIT)
  expect(splitFromValues({ T: 0, R: 0, L: 0 })).toEqual(DEFAULT_TURN_SPLIT)
})

it('sends fractions, not percents, as the turn_split form field', () => {
  expect(turnSplitWeights({ T: 80, R: 10, L: 10 })).toEqual({
    T: 0.8,
    R: 0.1,
    L: 0.1,
  })
  expect(turnSplitWeights({ T: 0, R: 0, L: 0 })).toEqual({
    T: 0.7,
    R: 0.15,
    L: 0.15,
  })
})

// --- Templates ---------------------------------------------------------------

it('templateFull is the full schema with exactly one example row', () => {
  expect(templateFull()).toBe(
    'intersection_id,approach,turn,time_start,time_end,vehicle_class,count\n' +
      'example-crossing,N,T,07:00,08:00,car,150\n',
  )
})

it('templateSimple is the totals schema with exactly one example row', () => {
  expect(templateSimple()).toBe(
    'time_start,time_end,count\n' + '07:00,08:00,300\n',
  )
})

it('both template links serve exactly the pinned contents', () => {
  const full = CSV_TEMPLATES.find((entry) => entry.id === 'full')
  const simple = CSV_TEMPLATES.find((entry) => entry.id === 'simple')
  expect(full?.content).toBe(templateFull())
  expect(simple?.content).toBe(templateSimple())
  expect(full?.filename).toBe('counts_template_full.csv')
  expect(simple?.filename).toBe('counts_template_simple.csv')
  // The simple one must say it is the realistic case, not the recommended one.
  expect(simple?.label).toContain('realistic case')
})

// --- Period chips and labels -------------------------------------------------

function period(status: PeriodSummary['status']): PeriodSummary {
  return {
    id: 'am_peak',
    label: 'AM Peak',
    window: '07:00-09:00',
    status,
    total_vehicles: 900,
    covered_minutes: 60,
    assumed_zero: [],
  }
}

it('complete is a green chip', () => {
  expect(formatChip(period('complete'))).toEqual({
    className: 'chip chip-complete',
    text: 'complete',
  })
})

it('no_data is an amber chip that tells the user to provide data', () => {
  const chip = formatChip(period('no_data'))
  expect(chip.className).toBe('chip chip-no-data')
  expect(chip.text).toContain('provide data')
  expect(chip.text).toBe(
    'no_data: provide data — the optimizer will not invent it',
  )
})

it('maps the contract format literals to the badge text', () => {
  expect(formatLabel('full')).toBe('full')
  expect(formatLabel('simple_approach')).toBe('simple per-approach')
  expect(formatLabel('simple_intersection')).toBe('simple totals')
})

it('measures a window and shows covered minutes against it', () => {
  expect(windowMinutes('07:00-09:00')).toBe(120)
  expect(windowMinutes('23:00-24:00')).toBe(60)
  expect(windowMinutes('not a window')).toBeNull()
  expect(coveredLabel(period('complete'))).toBe('60 of 120 min covered')
  expect(
    coveredLabel({ window: 'oops', covered_minutes: 25 }),
  ).toBe('25 min covered')
})

it('trims notes and drops blank lines, keeping order', () => {
  expect(
    notesLines(['header alias: vehicles read as count', '  ', ' lane rows summed']),
  ).toEqual(['header alias: vehicles read as count', 'lane rows summed'])
  expect(notesLines([])).toEqual([])
})

// --- Approach mapping --------------------------------------------------------

it('lists the distinct approach labels of a CSV in first-seen order', () => {
  const csv =
    'time_start,time_end,approach,count\n' +
    '07:00,08:00,NE,300\n' +
    '07:00,08:00,SW,280\n' +
    '08:00,09:00,NE,310\n'
  expect(csvApproachLabels(csv)).toEqual(['NE', 'SW'])
})

it('returns no labels for simple totals or an unparseable header', () => {
  expect(csvApproachLabels('time_start,time_end,count\n07:00,08:00,300\n')).toEqual(
    [],
  )
  expect(csvApproachLabels('')).toEqual([])
})

it('honours quoted labels and ignores a quoted comma in another column', () => {
  const csv =
    'approach,count,note\n' +
    '"NE","300","a, b"\n' +
    '"NE, north","10","c"\n'
  expect(csvApproachLabels(csv)).toEqual(['NE', 'NE, north'])
})

it('recognises a rejection message that needs the mapping step', () => {
  expect(
    mentionsApproachLabels(
      "unknown approach 'NE' after applying the approach mapping (CSV label 'NE'); " +
        'valid approaches at junction J1 are: N, E, S, W',
    ),
  ).toBe(true)
  expect(mentionsApproachLabels('count must be >= 0')).toBe(false)
  expect(APPROACH_TARGETS).toEqual(['N', 'E', 'S', 'W'])
})
