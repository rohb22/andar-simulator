/**
 * Pure helpers for the demand upload page (Task 4.5). No React, no fetch:
 * everything the page displays or sends that could silently be wrong — the
 * template file contents, the turn-split normalisation, the per-period status
 * chip, the notes/assumed lines, the CSV approach labels of the mapping step —
 * lives here so it is unit-tested.
 *
 * Labels follow the contract (docs/api.md): every inferred demand dimension is
 * rendered prefixed "assumed" (AGENTS.md §7), and a `no_data` period is never
 * filled with invented demand — the chip says so in words.
 */

import type { AssumptionValue, DemandFormat, PeriodSummary } from '../api/types'

/** The three CSV turn ids, in the contract's canonical order. */
export type TurnKey = 'T' | 'R' | 'L'

export const TURN_KEYS: readonly TurnKey[] = ['T', 'R', 'L']

/** One turn split as whole percent values, e.g. `{T: 70, R: 15, L: 15}`. */
export type TurnSplit = Record<TurnKey, number>

/**
 * The backend's `config.ASSUMED_TURN_SPLIT` (`{"T": 0.70, "R": 0.15,
 * "L": 0.15}`) as whole percents. Used as the all-zero guard and the seed when
 * the API returns no turn-split values; the UI labels it "assumed".
 */
export const DEFAULT_TURN_SPLIT: TurnSplit = { T: 70, R: 15, L: 15 }

/** The network labels the approach-mapping dropdown offers (AGENTS.md §7). */
export const APPROACH_TARGETS: readonly string[] = ['N', 'E', 'S', 'W']

// --- Template CSV contents ---------------------------------------------------

/**
 * The full schema of AGENTS.md §7 with ONE example row: one approach (N), one
 * turn (T), one bin (07:00-08:00), one class (`car`). Downloadable verbatim —
 * the test pins the exact bytes so the template cannot drift from the parser.
 */
export function templateFull(): string {
  return (
    'intersection_id,approach,turn,time_start,time_end,vehicle_class,count\n' +
    'example-crossing,N,T,07:00,08:00,car,150\n'
  )
}

/**
 * The simple-totals schema (`time_start,time_end,count`) with ONE example row.
 * This is the realistic upload when a client counts only how many vehicles
 * crossed, not how they were split by approach/turn/class.
 */
export function templateSimple(): string {
  return 'time_start,time_end,count\n' + '07:00,08:00,300\n'
}

// --- Turn split --------------------------------------------------------------

function clampPercent(value: number): number {
  if (!Number.isFinite(value)) return 0
  return Math.min(100, Math.max(0, value))
}

function roundTenth(value: number): number {
  return Math.round(value * 10) / 10
}

/**
 * Normalise three percent inputs to a split that sums to 100.
 *
 * The edited turn keeps its value EXACTLY (clamped to 0..100); the other two
 * rebalance to the remainder, keeping their mutual ratio when both are
 * non-zero. When only one of them is non-zero it absorbs the whole change —
 * the largest other. Tie / degenerate cases:
 *
 * - all three zero -> the assumed default split (70/15/15), never NaN;
 * - edited at 100 -> the other two become 0;
 * - one other at 0 -> the non-zero other takes the remainder.
 *
 * `edited` defaults to `T` because the middle turn is the usual thing to tune.
 */
export function normalizeTurnSplit(
  t: number,
  r: number,
  l: number,
  edited: TurnKey = 'T',
): TurnSplit {
  const values: TurnSplit = {
    T: clampPercent(t),
    R: clampPercent(r),
    L: clampPercent(l),
  }
  if (values.T + values.R + values.L === 0) return { ...DEFAULT_TURN_SPLIT }

  const kept = roundTenth(values[edited])
  const others = TURN_KEYS.filter((key) => key !== edited)
  const firstKey = others[0]
  const secondKey = others[1]

  const remaining = roundTenth(100 - kept)
  const firstValue = values[firstKey]
  const secondValue = values[secondKey]
  const otherTotal = firstValue + secondValue

  const firstShare =
    otherTotal === 0
      ? Math.round(remaining / 2)
      : Math.round((remaining * firstValue) / otherTotal)
  const first = Math.min(Math.max(firstShare, 0), remaining)

  const result: TurnSplit = { T: 0, R: 0, L: 0 }
  result[edited] = kept
  result[firstKey] = first
  result[secondKey] = roundTenth(remaining - first)
  return result
}

/**
 * The percent split the page seeds its inputs with, from the API's `values`
 * (fractions, e.g. `{"T": 0.70}`). `null` or all-zero values fall back to the
 * assumed default, which the panel labels.
 */
export function splitFromValues(
  values: Record<string, AssumptionValue> | null,
): TurnSplit {
  if (values === null) return { ...DEFAULT_TURN_SPLIT }
  const read = (key: TurnKey): number => {
    const raw = values[key]
    const number = typeof raw === 'number' ? raw : Number(raw)
    return Number.isFinite(number) ? roundTenth(number * 100) : 0
  }
  const split: TurnSplit = { T: read('T'), R: read('R'), L: read('L') }
  if (split.T + split.R + split.L === 0) return { ...DEFAULT_TURN_SPLIT }
  return split
}

/**
 * The `turn_split` form field of docs/api.md: fractions, not percents
 * (`{"T": 0.7, "R": 0.15, "L": 0.15}`). Rounded to 4 decimals; the backend
 * normalises the weights itself, so a tiny rounding residue is harmless.
 */
export function turnSplitWeights(split: TurnSplit): Record<TurnKey, number> {
  const total = split.T + split.R + split.L
  const source = total <= 0 ? DEFAULT_TURN_SPLIT : split
  return {
    T: Math.round((source.T / 100) * 10000) / 10000,
    R: Math.round((source.R / 100) * 10000) / 10000,
    L: Math.round((source.L / 100) * 10000) / 10000,
  }
}

// --- Per-period display ------------------------------------------------------

export interface ChipStyle {
  className: string
  text: string
}

/**
 * The status chip of one period. `complete` is green. `no_data` is amber and
 * uses the contract's wording (docs/api.md: "no_data periods must be filled by
 * the user: optimize refuses them") — the optimizer never invents demand.
 */
export function formatChip(period: Pick<PeriodSummary, 'status'>): ChipStyle {
  if (period.status === 'complete') {
    return { className: 'chip chip-complete', text: 'complete' }
  }
  return {
    className: 'chip chip-no-data',
    text: 'no_data: provide data — the optimizer will not invent it',
  }
}

/** Nominal length in minutes of a period window such as `"07:00-09:00"`. */
export function windowMinutes(window: string): number | null {
  const match = /^(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})$/.exec(window.trim())
  if (match === null) return null
  const start = Number(match[1]) * 60 + Number(match[2])
  const end = Number(match[3]) * 60 + Number(match[4])
  return end > start ? end - start : null
}

/**
 * `covered_minutes` shown against the period's own window — "45 of 120 min
 * covered" — so a partially covered period cannot look complete. Falls back to
 * the raw minutes when the window text is not parseable (never hides a number).
 */
export function coveredLabel(
  period: Pick<PeriodSummary, 'window' | 'covered_minutes'>,
): string {
  const nominal = windowMinutes(period.window)
  if (nominal === null) return `${period.covered_minutes} min covered`
  return `${period.covered_minutes} of ${nominal} min covered`
}

/** The `DemandSummary.format` badge text (docs/api.md literals). */
const FORMAT_LABELS: Record<DemandFormat, string> = {
  full: 'full',
  simple_approach: 'simple per-approach',
  simple_intersection: 'simple totals',
}

export function formatLabel(format: DemandFormat): string {
  return FORMAT_LABELS[format]
}

/**
 * The `demand.notes` lines as displayable text: trimmed, blank lines dropped,
 * order kept. These are informational (resolved header aliases, summed lane
 * rows) and are shown verbatim, never reworded.
 */
export function notesLines(notes: ReadonlyArray<string>): string[] {
  return notes.map((note) => note.trim()).filter((note) => note !== '')
}

// --- Approach-mapping step ---------------------------------------------------

/** Split one CSV physical line, honouring double-quoted cells. */
function splitCsvLine(line: string): string[] {
  const cells: string[] = []
  let current = ''
  let quoted = false

  for (let index = 0; index < line.length; index += 1) {
    const char = line[index]
    if (quoted) {
      if (char === '"') {
        if (line[index + 1] === '"') {
          current += '"'
          index += 1
        } else {
          quoted = false
        }
      } else {
        current += char
      }
    } else if (char === '"') {
      quoted = true
    } else if (char === ',') {
      cells.push(current)
      current = ''
    } else {
      current += char
    }
  }

  cells.push(current)
  return cells
}

/**
 * The distinct CSV approach labels of an uploaded file, in first-seen order, so
 * the mapping review step can offer one dropdown per label (AGENTS.md §7).
 *
 * Simple-totals files have no `approach` column, so this returns `[]` — the
 * mapping step is then unnecessary, not hidden. Blank labels are skipped.
 */
export function csvApproachLabels(text: string): string[] {
  const lines = text.split(/\r?\n/)
  let column = -1
  let dataStart = 0

  for (let index = 0; index < lines.length; index += 1) {
    if (lines[index].trim() === '') continue
    const header = splitCsvLine(lines[index]).map((cell) =>
      cell.trim().toLowerCase(),
    )
    column = header.indexOf('approach')
    dataStart = index + 1
    break
  }

  if (column < 0) return []

  const labels: string[] = []
  for (let index = dataStart; index < lines.length; index += 1) {
    if (lines[index].trim() === '') continue
    const label = (splitCsvLine(lines[index])[column] ?? '').trim()
    if (label !== '' && !labels.includes(label)) labels.push(label)
  }
  return labels
}

/**
 * True when a rejection message is about approach labels, i.e. the mapping
 * review step is the fix. The backend's own message lists the valid labels and
 * is rendered verbatim; this only decides whether the form is offered.
 */
export function mentionsApproachLabels(text: string): boolean {
  const lower = text.toLowerCase()
  return (
    lower.includes('unknown approach') ||
    lower.includes('valid approaches') ||
    lower.includes('approach map') ||
    lower.includes('valid (approach/turn) pairs')
  )
}

/**
 * One assumption value as display text. A movement map (the per-approach values
 * of `turn_split_adjusted`) prints as JSON; a plain fraction or unit prints as
 * itself. Rendering only — the backend's numbers are never recomputed here.
 */
export function assumptionValueText(value: AssumptionValue): string {
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}
