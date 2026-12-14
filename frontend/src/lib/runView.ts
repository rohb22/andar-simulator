/**
 * Pure display logic for the Run & results page (Task 4.6). No React, no fetch:
 * everything the page shows that could silently be wrong — which periods may be
 * run, the before/after bar numbers with their reported spread, the GEH badge
 * (always WITH its level), the exact cycle-line wording, the metric rows, the
 * candidate table, the cycle input parsing — lives here so it is unit-tested.
 *
 * Two rules from AGENTS.md §9/§10 drive the wording:
 *
 * * every result is a **simulated estimate**, never a field measurement;
 * * validation is shown with the level it was computed at (`turn`, `approach`,
 *   `intersection`), because a match at a coarse level says less than a match
 *   at turn level.
 *
 * Nothing here recomputes a metric: values are the API's own numbers, only
 * formatted for reading.
 */

import type {
  BaselineMode,
  BaselineRequest,
  DemandSummary,
  GehLevel,
  GehReport,
  Metrics,
  OptimizeRequest,
  TimingPlan,
} from '../api/types'
import { formatChip } from './demandView'

// --- Period selector ---------------------------------------------------------

/** One period row of the selector. `reason` is why it cannot be run. */
export interface PeriodOption {
  id: string
  label: string
  window: string
  totalVehicles: number
  selectable: boolean
  /** Only set for `no_data`: the contract's refusal, in words. */
  reason: string | null
  chipClassName: string
  chipText: string
}

/**
 * The stored demand's periods as selector rows, in the API's order.
 *
 * `complete` periods are selectable. A `no_data` period is shown but disabled
 * with the reason: the optimizer never invents demand (AGENTS.md §7), so it
 * must not be runnable from the UI either. No stored demand at all -> no rows.
 */
export function periodOptions(demand: DemandSummary | null): PeriodOption[] {
  if (demand === null) return []
  return demand.periods.map((period) => {
    const selectable = period.status === 'complete'
    const chip = formatChip(period)
    return {
      id: period.id,
      label: period.label,
      window: period.window,
      totalVehicles: period.total_vehicles,
      selectable,
      reason: selectable ? null : chip.text,
      chipClassName: chip.className,
      // The full refusal is the `reason` line; the chip stays short.
      chipText: selectable ? 'complete' : 'no_data',
    }
  })
}

// --- Cycle and hold inputs ---------------------------------------------------

export interface CycleInput {
  /** The cycle in seconds to send, or null when Webster should choose. */
  value: number | null
  /** A plain-language reason the input cannot be sent; null when usable. */
  error: string | null
}

/**
 * Parse the optional operator cycle input.
 *
 * Blank = Webster chooses (`null`, no error). A whole positive number of
 * seconds is sent as is; the backend's own `MIN_CYCLE_S..MAX_CYCLE_S` bounds
 * are NOT duplicated here — an out-of-range value must come back from the API
 * as a verbatim `400 VALIDATION`, never be silently clamped client-side.
 */
export function parseCycleInput(raw: string): CycleInput {
  const text = raw.trim()
  if (text === '') return { value: null, error: null }

  const number = Number(text)
  if (!Number.isFinite(number)) {
    return { value: null, error: 'cycle must be a number of seconds' }
  }
  if (!Number.isInteger(number)) {
    return { value: null, error: 'cycle must be a whole number of seconds' }
  }
  if (number <= 0) {
    return { value: null, error: 'cycle must be greater than 0 s' }
  }
  return { value: number, error: null }
}

// --- Minimum hold input ------------------------------------------------------

/**
 * The backend's field floor and allowed range for a phase hold (config
 * MIN_HOLD_S / MIN_HOLD_MIN / MIN_HOLD_MAX). The UI needs the same numbers to
 * label its default and refuse an impossible form value before sending; the
 * API still validates, so a mismatch can never be silently accepted.
 */
export const MIN_HOLD_RANGE_S = { min: 7, max: 40, default: 10 } as const

/** The backend's longest allowed rotation (config MAX_CYCLE_S), shown as a limit. */
export const MAX_CYCLE_S = 240

export interface MinHoldInput {
  /** The hold to send, or null when the backend default should apply. */
  value: number | null
  /** A plain-language reason the input cannot be sent; null when usable. */
  error: string | null
}

/**
 * Parse the optional minimum-hold input.
 *
 * Blank = the backend's 10 s default (`null`, no error). A whole number inside
 * 7..40 is sent as is. Anything else is refused in the form with a plain
 * reason: the backend would answer `400 VALIDATION` anyway, and a silently
 * clamped hold would change who is credited with the plan's timing.
 */
export function parseMinHoldInput(raw: string): MinHoldInput {
  const text = raw.trim()
  if (text === '') return { value: null, error: null }

  const number = Number(text)
  if (!Number.isFinite(number)) {
    return { value: null, error: 'minimum hold must be a number of seconds' }
  }
  if (!Number.isInteger(number)) {
    return {
      value: null,
      error: 'minimum hold must be a whole number of seconds',
    }
  }
  if (number < MIN_HOLD_RANGE_S.min || number > MIN_HOLD_RANGE_S.max) {
    return {
      value: null,
      error: `minimum hold must be between ${MIN_HOLD_RANGE_S.min} and ${MIN_HOLD_RANGE_S.max} seconds`,
    }
  }
  return { value: number, error: null }
}

/**
 * The `POST /optimize` body: every period with complete counts, the optional
 * fixed cycle, the optional minimum hold, and the comparison baseline. Empty
 * inputs are omitted so the backend's own defaults apply (10 s hold, Webster's
 * cycle, unregulated baseline), never re-sent here as if the browser had chosen
 * them. A fixed cycle is applied to every analyzed period; leaving it blank is
 * the normal path.
 */
export function optimizeRequest(
  periodIds: string | readonly string[],
  cycle: CycleInput,
  minHold: MinHoldInput,
  baseline: BaselineRequest | null = null,
): OptimizeRequest {
  const periods = typeof periodIds === 'string' ? [periodIds] : [...periodIds]
  return {
    periods,
    ...(minHold.value === null ? {} : { min_hold_s: minHold.value }),
    ...(cycle.value === null || periods.length === 0
      ? {}
      : {
          period_cycles: Object.fromEntries(
            periods.map((periodId) => [periodId, cycle.value as number]),
          ),
        }),
    ...(baseline === null ? {} : { baseline }),
  }
}

// --- Comparison baseline -----------------------------------------------------

/**
 * The three "Current arrangement" choices, in product wording. The backend
 * default is the first one, so a default request omits the field entirely.
 */
export const BASELINE_OPTIONS: ReadonlyArray<{
  value: BaselineMode
  label: string
}> = [
  {
    value: 'unregulated',
    label: 'Unregulated (default — no signal or officer)',
  },
  { value: 'imported', label: 'As imported with the map' },
  { value: 'entered', label: 'Enter current timing…' },
]

/**
 * The backend's clearance after every phase change (`config.YELLOW_S` +
 * `config.ALL_RED_S`). The UI needs it to show the cycle the entered greens
 * produce; it is labeled as the tool's clearance and never used as a metric.
 */
export const CLEARANCE_PER_CHANGE_S = 4

/** The raw form state of the "Current arrangement" choice. */
export interface BaselineChoice {
  mode: BaselineMode
  /** One green input per derived phase, in the phase plan's order (raw text). */
  greens: string[]
}

export interface BaselineInput {
  /** The body field to send, or null to let the server default apply. */
  request: BaselineRequest | null
  /** A plain-language reason the choice cannot be sent; null when usable. */
  error: string | null
}

/**
 * Parse the "Current arrangement" choice into the `baseline` request field.
 *
 * `unregulated` is the server default, so it sends nothing (`null`): the
 * browser does not restate a default it could get wrong. `imported` sends only
 * its mode. `entered` needs one whole, positive green per derived phase; an
 * empty or incomplete list is refused here with a plain reason (the backend
 * also answers `400`, so nothing is silently padded or clamped).
 */
export function parseBaselineInput(
  choice: BaselineChoice,
  phaseCount: number,
): BaselineInput {
  if (choice.mode === 'unregulated') return { request: null, error: null }
  if (choice.mode === 'imported') {
    return { request: { mode: 'imported' }, error: null }
  }

  if (phaseCount <= 0) {
    return {
      request: null,
      error:
        'there are no phases to enter timing for yet — open the phase plan once it has loaded',
    }
  }
  if (choice.greens.length !== phaseCount) {
    return {
      request: null,
      error: `enter one green for each of the ${phaseCount} phases`,
    }
  }

  const greens: number[] = []
  for (const [index, raw] of choice.greens.entries()) {
    const text = raw.trim()
    const value = Number(text)
    if (text === '' || !Number.isFinite(value)) {
      return {
        request: null,
        error: `enter the current green for phase ${index + 1} in seconds`,
      }
    }
    if (!Number.isInteger(value) || value <= 0) {
      return {
        request: null,
        error: `the current green for phase ${index + 1} must be a whole number of seconds greater than 0`,
      }
    }
    greens.push(value)
  }
  return { request: { mode: 'entered', greens }, error: null }
}

/**
 * The cycle the entered greens produce: every green plus one clearance per
 * change. `null` when any green is not a usable number, so the form shows no
 * cycle rather than a made-up one.
 */
export function enteredCycleSeconds(greens: string[]): number | null {
  if (greens.length === 0) return null
  let total = 0
  for (const raw of greens) {
    const text = raw.trim()
    const value = Number(text)
    if (text === '' || !Number.isFinite(value) || !Number.isInteger(value) || value <= 0) {
      return null
    }
    total += value + CLEARANCE_PER_CHANGE_S
  }
  return total
}

// --- Before/after bars -------------------------------------------------------

export type MetricKey = 'avg_delay_s' | 'avg_queue_veh' | 'throughput_vph'

/**
 * One before/after side of a bar chart. `score_std` is the only spread the
 * stored `PlanOutput.before/after` may carry (audit DRIFT-2: the copies are an
 * 8-field summary); absent -> no error bar is drawn, never a zero-width lie
 * presented as measured variance.
 */
export type MetricSide = Pick<Metrics, MetricKey> & { score_std?: number }

export interface MetricBar {
  key: MetricKey
  /** Human label, e.g. `"avg delay"`. */
  metric: string
  /** Unit, kept apart so the chart title can say `avg delay (s)`. */
  unit: string
  before: number
  after: number
  /** `[value - score_std, value + score_std]`, or null when not reported. */
  before_range: [number, number] | null
  after_range: [number, number] | null
}

const BAR_METRICS: ReadonlyArray<{
  key: MetricKey
  metric: string
  unit: string
}> = [
  { key: 'avg_delay_s', metric: 'avg delay', unit: 's' },
  { key: 'avg_queue_veh', metric: 'avg queue', unit: 'veh' },
  { key: 'throughput_vph', metric: 'throughput', unit: 'vph' },
]

function spreadRange(value: number, std: number | undefined): [number, number] | null {
  if (typeof std !== 'number' || !Number.isFinite(std) || std <= 0) return null
  // Two decimals keeps the chart's whisker geometry free of FP noise; the
  // displayed before/after values themselves are the API's untouched numbers.
  const round = (input: number) => Math.round(input * 100) / 100
  return [round(value - std), round(value + std)]
}

/**
 * The three grouped-bar rows of one period: avg delay (s), avg queue (veh),
 * throughput (vph), each with the before and after value and — when the result
 * reports `score_std` — the seed spread as an error-bar range.
 *
 * The values are the API's numbers; the only arithmetic is the symmetric
 * `value ± std` range geometry for the chart. The UI labels what the spread is
 * (`score_std`, the run score's seed variance), so it is never mistaken for a
 * per-metric confidence interval.
 */
export function barData(before: MetricSide, after: MetricSide): MetricBar[] {
  return BAR_METRICS.map(({ key, metric, unit }) => ({
    key,
    metric,
    unit,
    before: before[key],
    after: after[key],
    before_range: spreadRange(before[key], before.score_std),
    after_range: spreadRange(after[key], after.score_std),
  }))
}

// --- GEH badge ---------------------------------------------------------------

const LEVEL_LABELS: Record<GehLevel, string> = {
  turn: 'turn',
  approach: 'approach',
  intersection: 'intersection',
}

export interface GehBadgeView {
  /** `chip chip-complete` (matches), `chip chip-mismatch`, `chip chip-grey`. */
  className: string
  /** Status AND level, e.g. `"matches — turn level"`. */
  label: string
  /** One line of supporting detail (pairs below GEH 5, or why not). */
  detail: string
}

/** Percent without trailing zeros: `100`, `87.5`. */
function formatPercent(value: number): string {
  if (!Number.isFinite(value)) return 'n/a'
  return Number.isInteger(value) ? String(value) : String(Math.round(value * 10) / 10)
}

/**
 * The validation badge. The level is always part of the label: a `matches`
 * computed from four approach totals is a weaker statement than one computed
 * from every turn, and the reader must be able to see which it is.
 *
 * `matches` is green, `does_not_match` red, `no_data` grey. A `no_data` report
 * says so in words — never green, never hidden (AGENTS.md §10).
 */
export function gehBadge(report: GehReport): GehBadgeView {
  const level = LEVEL_LABELS[report.level] ?? report.level

  if (report.status === 'matches') {
    return {
      className: 'chip chip-complete',
      label: `matches — ${level} level`,
      detail: `${formatPercent(report.pct_under_5)}% of pairs below GEH 5`,
    }
  }
  if (report.status === 'does_not_match') {
    return {
      className: 'chip chip-mismatch',
      label: `does not match — ${level} level`,
      detail: `${formatPercent(report.pct_under_5)}% of pairs below GEH 5`,
    }
  }
  return {
    className: 'chip chip-grey',
    label: `no data — ${level} level`,
    detail: 'no observed counts to validate against',
  }
}

// --- Cycle line --------------------------------------------------------------

function formatSeconds(value: number): string {
  return Number.isInteger(value) ? String(value) : String(Math.round(value * 10) / 10)
}

/**
 * The plan's cycle line.
 *
 * When a human set the cycle (`cycle_source === "operator"`), the line says
 * exactly **"operator-set — split by demand"**: the tool split the fixed cycle
 * by demand, it did not choose it (AGENTS.md §9, the ANDAR field workflow).
 * Webster's own choice is labeled as such. Clearance is reported both times.
 */
export function cycleLine(plan: TimingPlan): string {
  const cycle = `Cycle ${formatSeconds(plan.cycle_s)} s`
  const clearance = `yellow ${formatSeconds(plan.yellow_s)} s, all-red ${formatSeconds(plan.all_red_s)} s`
  const source =
    plan.cycle_source === 'operator'
      ? 'operator-set — split by demand'
      : 'chosen by Webster from demand'
  return `${cycle} — ${source} (${clearance})`
}

// --- Metric rows -------------------------------------------------------------

export interface MetricRow {
  label: string
  value: string
}

/** Display formatting only: integers stay integers, floats get 2 decimals. */
function formatNumber(value: number): string {
  if (!Number.isFinite(value)) return 'n/a'
  if (Number.isInteger(value)) return String(value)
  return String(Math.round(value * 100) / 100)
}

/**
 * The `Metrics` table rows, in a fixed reading order: the three headline
 * numbers first, then the run's own bookkeeping (inserted/completed,
 * teleports/collisions, window, seeds, score, weights).
 *
 * Accepts a partial body: the stored `PlanOutput.before/after` copies carry
 * only 8 of the 15 fields (audit DRIFT-2), so a missing field is omitted
 * rather than printed as a made-up zero.
 */
export function metricsRows(metrics: Partial<Metrics>): MetricRow[] {
  const rows: MetricRow[] = []
  const add = (label: string, value: string | null) => {
    if (value !== null) rows.push({ label, value })
  }
  const addNumber = (label: string, key: keyof Metrics) => {
    const value = metrics[key]
    if (typeof value === 'number') add(label, formatNumber(value))
  }

  addNumber('avg delay (s)', 'avg_delay_s')
  addNumber('avg queue (veh)', 'avg_queue_veh')
  addNumber('max queue (veh)', 'max_queue_veh')
  addNumber('throughput (vph)', 'throughput_vph')
  addNumber('inserted (veh)', 'inserted')
  addNumber('completed (veh)', 'completed')
  addNumber('teleports', 'teleports')
  addNumber('collisions', 'collisions')
  addNumber('warm-up (s)', 'warmup_s')
  addNumber('evaluated (s)', 'eval_s')

  if (Array.isArray(metrics.seeds)) {
    add('seeds', metrics.seeds.map((seed) => String(seed)).join(', '))
  }
  addNumber('score', 'score')
  addNumber('score std (seeds)', 'score_std')

  if (metrics.weights !== undefined && metrics.weights !== null) {
    const weights = Object.entries(metrics.weights)
      .map(([key, value]) => `${key}=${formatNumber(value)}`)
      .join(', ')
    if (weights !== '') add('weights', weights)
  }

  return rows
}

// --- Candidate table ---------------------------------------------------------

/** One `candidates_top10` entry as the backend emits it (raw period dict). */
export interface CandidateEntry {
  plan: TimingPlan
  score_mean: number
  score_std: number
}

export interface CandidateRow {
  rank: number
  cycleS: number
  /** Per-phase greens in plan order, e.g. `"Northbound 21 · Eastbound 16"`. */
  phaseGreens: string
  scoreMean: string
  scoreStd: string
}

/**
 * The candidate's greens, one per single-approach phase, in the plan's order.
 * A phase with a blank name is labelled by its place ("phase 2") rather than
 * printing an empty label.
 */
function phaseGreensText(plan: TimingPlan): string {
  return plan.phases
    .map((phase, index) => {
      const name = phase.name.trim() === '' ? `phase ${index + 1}` : phase.name
      return `${name} ${phase.green_s}`
    })
    .join(' · ')
}

/**
 * Rows for the candidate table, in the API's rank order (best first). The
 * table only exists when the stored result carries `candidates_top10`; an
 * absent list returns no rows and the UI says the payload did not include it,
 * rather than inventing a table.
 */
export function candidateRows(
  entries: ReadonlyArray<CandidateEntry> | null | undefined,
): CandidateRow[] {
  if (entries === null || entries === undefined) return []
  return entries.map((entry, index) => ({
    rank: index + 1,
    cycleS: entry.plan.cycle_s,
    phaseGreens: phaseGreensText(entry.plan),
    scoreMean: formatNumber(entry.score_mean),
    scoreStd: formatNumber(entry.score_std),
  }))
}
