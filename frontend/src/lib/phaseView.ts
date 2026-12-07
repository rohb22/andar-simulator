/**
 * Pure display/edit logic for single-approach phase plans (Task P.5). No React,
 * no fetch: the reorder rule, the default phase name, the save payload shape
 * and the field-rotation wording live here so they are unit-tested.
 *
 * The phase model (docs/api.md): one approach per phase, so a phase is named
 * for an operator ("Northbound", "X Street", "Arm <edge>") and the rotation
 * instruction stays one unambiguous sentence. There is deliberately NO
 * two-street ("NS"/"EW") abstraction here — reintroducing one would be the
 * legacy model the phase plan replaces (docs/ui-design.md).
 */

import type { Phase, PhasePlanEntry, PhasePlanRequest, Turn } from '../api/types'

/** Operator-facing names for an unambiguous compass approach label. */
const COMPASS_NAMES: Record<string, string> = {
  N: 'Northbound',
  E: 'Eastbound',
  S: 'Southbound',
  W: 'Westbound',
}

/** The "hold" line of every MOVE step (docs/ui-design.md). */
export const ROTATION_HOLD_TEXT = 'Hold all other approaches'

// --- Reordering --------------------------------------------------------------

/**
 * Move one phase `delta` places (normally -1 or +1) and return a NEW list.
 *
 * Out-of-range moves are no-ops: the first phase cannot move up, the last
 * cannot move down, and an unknown `index` leaves the order untouched. The
 * input array is never mutated — the editor keeps its previous order for the
 * "unchanged" check and a rejected save.
 */
export function reorder<T>(
  items: ReadonlyArray<T>,
  index: number,
  delta: number,
): T[] {
  const copy = items.slice()
  if (!Number.isInteger(index) || index < 0 || index >= copy.length) return copy
  const target = index + delta
  if (!Number.isInteger(target) || target < 0 || target >= copy.length) {
    return copy
  }
  const [moved] = copy.splice(index, 1)
  copy.splice(target, 0, moved)
  return copy
}

// --- Naming ------------------------------------------------------------------

/**
 * The default phase name for an approach, matching the backend's defaults:
 * a compass label becomes the operator word ("N" → "Northbound"), and an id
 * without a usable label becomes "Arm <edge>" (the human renames it).
 *
 * Used when a plan arrives with a blank name so the editor never shows an
 * empty, unsavable field without saying what the arm is.
 */
export function phaseNameDefault(labelOrEdge: string): string {
  const cleaned = labelOrEdge.trim()
  if (cleaned === '') return 'Unnamed approach'
  return COMPASS_NAMES[cleaned] ?? `Arm ${cleaned}`
}

/** One real turn, read-only in the editor: `N→E L`. */
export function turnText(turn: Pick<Turn, 'from_label' | 'to_label' | 'turn'>): string {
  return `${turn.from_label}→${turn.to_label} ${turn.turn}`
}

// --- Save payload ------------------------------------------------------------

/**
 * The `POST /projects/{id}/phases` body: the FULL list in editor order (the
 * endpoint replaces the stored plan, it is never a delta). Names and movements
 * are copied verbatim; the backend owns validation.
 */
export function savePayload(
  phases: ReadonlyArray<PhasePlanEntry>,
): PhasePlanRequest {
  return {
    phases: phases.map((phase) => ({
      id: phase.id,
      name: phase.name,
      movements: phase.movements.map(
        ([fromEdge, toEdge]) => [fromEdge, toEdge] as [string, string],
      ),
    })),
  }
}

// --- Field rotation ----------------------------------------------------------

/**
 * The exact MOVE line of a rotation step (docs/ui-design.md):
 * `Let <phase.name> traffic go`. A blank name falls back to a plain phrase
 * rather than printing "Let  traffic go".
 */
export function rotationStepText(phase: Pick<Phase, 'name'>): string {
  const name = phase.name.trim()
  return `Let ${name === '' ? 'this approach' : name} traffic go`
}
