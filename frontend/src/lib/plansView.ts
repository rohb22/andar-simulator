/**
 * Pure display logic for the Plans tab (Task 4.7). No React, no fetch: the card
 * order, the `kind` badge, the `cycle_source` chip wording, the "ASSUMED"
 * demand lines and the before/after deltas live here so they are unit-tested.
 *
 * The single rule that shapes this module (AGENTS.md §9): the plan `text` is
 * the backend's own, human-executable recommendation. The frontend renders it
 * preformatted and never rewords, reorders or recomposes an enforcer
 * instruction. Everything else on a card is secondary metadata from the
 * structured `PlanOutput` fields.
 */

import type {
  Assumption,
  BaselineInfo,
  Improvement,
  PlanKind,
  PlanOutput,
  Recommendation,
  TimingConstraints,
  TimingPlan,
} from '../api/types'

// --- Card order --------------------------------------------------------------

/** Minutes after midnight of a `"HH:MM-HH:MM"` window's start, or null. */
function windowStartMinute(window: string): number | null {
  const match = /^(\d{1,2}):(\d{2})/.exec(window.trim())
  if (match === null) return null
  const hours = Number(match[1])
  const minutes = Number(match[2])
  if (hours > 23 || minutes > 59) return null
  return hours * 60 + minutes
}

/**
 * The plans as cards, earliest time-of-day first (AM peak -> midday -> PM peak
 * -> night).
 *
 * The order is read from each plan's own `window`, never from a period-id list
 * baked into the frontend: the period boundaries are backend config
 * (`config.PERIODS`) that the UI must not duplicate. The backend already emits
 * plans in that order; a plan whose window cannot be parsed keeps its API
 * position at the end rather than being dropped or guessed. The sort is stable,
 * so equal windows keep the API's order.
 */
export function planCards(plans: ReadonlyArray<PlanOutput>): PlanOutput[] {
  return plans
    .map((plan, index) => ({
      plan,
      index,
      start: windowStartMinute(plan.window),
    }))
    .sort((a, b) => {
      const aStart = a.start ?? Number.POSITIVE_INFINITY
      const bStart = b.start ?? Number.POSITIVE_INFINITY
      if (aStart !== bStart) return aStart - bStart
      return a.index - b.index
    })
    .map((entry) => entry.plan)
}

// --- Rotation clock ----------------------------------------------------------

export interface RotationClockStep {
  /** Clock time the green starts, e.g. `"07:00:00"`. */
  start: string
  /** Clock time the green ends, e.g. `"07:00:13"`. */
  end: string
}

/** `HH:MM:SS` for seconds after midnight, wrapped back into a day. */
function clockLabel(totalSeconds: number): string {
  const secondsInDay = ((Math.round(totalSeconds) % 86400) + 86400) % 86400
  const hours = Math.floor(secondsInDay / 3600)
  const minutes = Math.floor((secondsInDay % 3600) / 60)
  const seconds = secondsInDay % 60
  const pad = (value: number) => String(value).padStart(2, '0')
  return `${pad(hours)}:${pad(minutes)}:${pad(seconds)}`
}

/**
 * The clock interval of every MOVE row, counted from the period's start.
 *
 * Each green begins after the previous phase's green AND clearance, so the
 * rows line up with a timer a traffic enforcer actually runs. Labels wrap at
 * midnight for the night period (`22:00-06:00`), and an unreadable window
 * returns `null` so the card shows no clock rather than a guessed one. The
 * window's end is not used: the card already says "Repeat from step 1".
 */
export function rotationClock(
  window: string,
  phases: ReadonlyArray<{ green_s: number }>,
  clearanceSeconds: number,
): RotationClockStep[] | null {
  const startMinute = windowStartMinute(window)
  if (startMinute === null) return null

  const clearance = Math.round(clearanceSeconds)
  let cursor = startMinute * 60

  return phases.map((phase) => {
    const start = cursor
    cursor += Math.round(phase.green_s)
    const end = cursor
    cursor += clearance
    return { start: clockLabel(start), end: clockLabel(end) }
  })
}

// --- Kind badge --------------------------------------------------------------

/** The `PlanOutput.kind` literals as the card badge shows them. */
const KIND_LABELS: Record<PlanKind, string> = {
  signalized: 'signalized',
  enforcer: 'enforcer',
}

/**
 * The badge text for a plan kind. `enforcer` means a hand-held plan for an
 * unsignalized junction; `signalized` means controller timing. The words match
 * the contract literals so the badge cannot drift from `docs/api.md`.
 */
export function badgeLabel(kind: PlanKind): string {
  return KIND_LABELS[kind]
}

// --- Verdict banner ----------------------------------------------------------

export interface VerdictBanner {
  /** Green (apply), amber (keep current) or red (not feasible) banner classes. */
  className: string
  /** The short product label above the backend's verdict sentence. */
  label: string
  /** The backend's `recommendation.text`, rendered verbatim. */
  text: string
}

/**
 * The verdict banner at the top of a period result or plan card.
 *
 * The three backend verdicts map to one banner each: green "Recommended",
 * amber "Not recommended" and red "Cannot run one direction at a time". The
 * sentence itself is the backend's own text and is never reworded here. A
 * result stored before verdicts existed has no recommendation and shows no
 * banner rather than an invented one.
 */
export function verdictBanner(
  recommendation: Recommendation | undefined,
): VerdictBanner | null {
  if (recommendation === undefined) return null
  if (recommendation.kind === 'apply_rotation') {
    return {
      className: 'verdict-banner verdict-apply',
      label: 'Recommended',
      text: recommendation.text,
    }
  }
  if (recommendation.kind === 'keep_current') {
    return {
      className: 'verdict-banner verdict-keep',
      label: 'Not recommended',
      text: recommendation.text,
    }
  }
  if (recommendation.kind === 'not_feasible') {
    return {
      className: 'verdict-banner verdict-not-feasible',
      label: 'Cannot run one direction at a time',
      text: recommendation.text,
    }
  }
  return null
}

// --- Cycle-source chip -------------------------------------------------------

export interface CycleChip {
  /** `operator-set` is highlighted (amber); Webster's choice is quiet. */
  className: string
  text: string
}

/**
 * The `cycle_source` chip.
 *
 * When a human fixed the cycle, the chip says exactly **"operator-set"** and is
 * highlighted: the optimizer only split that cycle by demand, it did not choose
 * it (AGENTS.md §9). Webster's own choice is labeled plainly, never as
 * operator-set.
 */
export function cycleChip(plan: Pick<TimingPlan, 'cycle_source'>): CycleChip {
  if (plan.cycle_source === 'operator') {
    return { className: 'badge warning', text: 'operator-set' }
  }
  return { className: 'badge muted', text: 'webster' }
}

// --- Assumed demand lines ----------------------------------------------------

/**
 * The plan's carried-over demand assumptions, one line each, every line
 * prefixed **ASSUMED** (AGENTS.md §7). The wording is the backend's `detail`;
 * the frontend adds only the label.
 */
export function assumedLines(assumptions: ReadonlyArray<Assumption>): string[] {
  return assumptions.map(
    (assumption) => `ASSUMED — ${assumption.kind}: ${assumption.detail}`,
  )
}

// --- Timing-constraint badge -------------------------------------------------

export interface TimingBadge {
  /** Chip classes, shared with the other small badges. */
  className: string
  /** Product wording, e.g. "Minimum hold 20 s applied". */
  text: string
}

/**
 * The badge shown next to a plan's cycle: which bound shaped it, in product
 * words rather than the API's literals.
 *
 * A result stored before operator clamps existed carries no `constraints`;
 * that returns `null` so the card shows nothing instead of claiming an
 * "optimal" plan the backend never called optimal.
 */
export function timingBadge(
  constraints: TimingConstraints | undefined,
): TimingBadge | null {
  if (constraints === undefined) return null

  if (constraints.binding.includes('fixed_cycle') && constraints.fixed_cycle_s !== null) {
    return {
      className: 'badge warning',
      text: `Fixed cycle ${constraints.fixed_cycle_s} s`,
    }
  }
  if (constraints.binding.includes('min_hold')) {
    return {
      className: 'badge warning',
      text: `Minimum hold ${constraints.min_hold_s} s applied`,
    }
  }
  if (constraints.binding.includes('max_cycle')) {
    return {
      className: 'badge warning',
      text: `Maximum cycle ${constraints.max_cycle_s} s applied`,
    }
  }
  return { className: 'badge muted', text: 'Optimal for these counts' }
}

/**
 * The backend's own `Why:` sentence, or `null` when the plan text has none.
 *
 * The plan text is the human-executable recommendation (AGENTS.md §9), so the
 * sentence is returned verbatim — no rewording, no recomposition. A result
 * stored before operator clamps existed has no `Why:` line and shows none.
 */
export function planWhyText(text: string): string | null {
  const line = text
    .split(/\r?\n/)
    .map((entry) => entry.trim())
    .find((entry) => entry.startsWith('Why:'))
  return line ?? null
}

// --- Explicit comparison baseline -------------------------------------------

/**
 * The "Compared with:" sentence for a result or plan card.
 *
 * The description is the backend's own product copy (unregulated junction,
 * imported program, or the operator's entered plan); the prefix is the one
 * product wording added here. A result stored before explicit baselines
 * existed carries none, and `null` means the UI shows no line rather than
 * guessing what "current" was.
 */
export function comparedWithText(
  baseline: BaselineInfo | undefined,
): string | null {
  if (baseline === undefined) return null
  const description = baseline.description.trim()
  if (description === '') return null
  return `Compared with: ${description}`
}

// --- Improvement deltas ------------------------------------------------------

export interface ImprovementRow {
  label: string
  /** The API's delta, signed and formatted; never recomputed. */
  value: string
}

/** Display formatting only: integers stay integers, floats get 2 decimals. */
function formatNumber(value: number): string {
  if (!Number.isFinite(value)) return 'n/a'
  if (Number.isInteger(value)) return String(value)
  return String(Math.round(value * 100) / 100)
}

function signedDelta(value: number, unit: string): string {
  const text = formatNumber(value)
  // `after - before`: negative delay/queue and positive throughput are the
  // improvement, so the sign is shown and left for the reader to interpret.
  return value > 0 ? `+${text} ${unit}` : `${text} ${unit}`
}

/**
 * The before/after deltas as small secondary rows. Each value is the API's
 * `improvement` field, signed and formatted — the page never subtracts metrics
 * itself (AGENTS.md §14: no client-side recomputation of results).
 */
export function improvementRows(improvement: Improvement): ImprovementRow[] {
  return [
    { label: 'delay', value: signedDelta(improvement.delay_delta_s, 's') },
    { label: 'queue', value: signedDelta(improvement.queue_delta_veh, 'veh') },
    {
      label: 'throughput',
      value: signedDelta(improvement.throughput_delta_vph, 'vph'),
    },
  ]
}
