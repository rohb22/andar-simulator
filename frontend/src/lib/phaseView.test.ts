import { expect, it } from 'vitest'

import type { PhasePlanEntry, Phase } from '../api/types'
import {
  ROTATION_HOLD_TEXT,
  phaseNameDefault,
  reorder,
  rotationStepText,
  savePayload,
  turnText,
} from './phaseView'

// Expected strings and orders are written out by hand from docs/api.md,
// docs/ui-design.md and the Task P.5 text — not derived from a run of the code.

const PHASES: PhasePlanEntry[] = [
  { id: 'p1', name: 'Northbound', movements: [['201', '-202']] },
  { id: 'p2', name: 'Eastbound', movements: [['202', '-203']] },
  { id: 'p3', name: 'Southbound', movements: [['203', '-204']] },
]

// --- reorder -----------------------------------------------------------------

it('moves a phase down and up, returning a new list each time', () => {
  const down = reorder(PHASES, 0, 1)
  expect(down.map((phase) => phase.id)).toEqual(['p2', 'p1', 'p3'])

  const up = reorder(PHASES, 2, -1)
  expect(up.map((phase) => phase.id)).toEqual(['p1', 'p3', 'p2'])
})

it('does not move the first phase up', () => {
  expect(reorder(PHASES, 0, -1).map((phase) => phase.id)).toEqual([
    'p1',
    'p2',
    'p3',
  ])
})

it('does not move the last phase down', () => {
  expect(reorder(PHASES, 2, 1).map((phase) => phase.id)).toEqual([
    'p1',
    'p2',
    'p3',
  ])
})

it('leaves the order untouched for an unknown index or a zero delta', () => {
  expect(reorder(PHASES, -1, 1).map((phase) => phase.id)).toEqual([
    'p1',
    'p2',
    'p3',
  ])
  expect(reorder(PHASES, 3, -1).map((phase) => phase.id)).toEqual([
    'p1',
    'p2',
    'p3',
  ])
  expect(reorder(PHASES, 1, 0).map((phase) => phase.id)).toEqual([
    'p1',
    'p2',
    'p3',
  ])
})

it('never mutates the input list', () => {
  const input = PHASES.slice()
  reorder(input, 0, 1)
  expect(input.map((phase) => phase.id)).toEqual(['p1', 'p2', 'p3'])
})

it('handles an empty plan', () => {
  expect(reorder([], 0, 1)).toEqual([])
})

// --- phaseNameDefault --------------------------------------------------------

it('names a compass approach the way an operator says it', () => {
  expect(phaseNameDefault('N')).toBe('Northbound')
  expect(phaseNameDefault('E')).toBe('Eastbound')
  expect(phaseNameDefault('S')).toBe('Southbound')
  expect(phaseNameDefault('W')).toBe('Westbound')
})

it('names an unlabelled arm by its edge id', () => {
  expect(phaseNameDefault('358358371#4')).toBe('Arm 358358371#4')
  // Trims the edge id so a stray space cannot change the name.
  expect(phaseNameDefault(' 201 ')).toBe('Arm 201')
})

it('has a plain fallback for a blank approach', () => {
  expect(phaseNameDefault('')).toBe('Unnamed approach')
})

// --- turnText ----------------------------------------------------------------

it('lists a real turn as from -> to plus its turn type', () => {
  expect(turnText({ from_label: 'N', to_label: 'E', turn: 'L' })).toBe('N→E L')
})

// --- savePayload -------------------------------------------------------------

it('posts the full list in editor order with names and movements', () => {
  expect(savePayload(PHASES)).toEqual({
    phases: [
      { id: 'p1', name: 'Northbound', movements: [['201', '-202']] },
      { id: 'p2', name: 'Eastbound', movements: [['202', '-203']] },
      { id: 'p3', name: 'Southbound', movements: [['203', '-204']] },
    ],
  })
})

it('keeps a renamed phase and an empty movement list verbatim', () => {
  expect(
    savePayload([{ id: 'p9', name: 'X Street', movements: [] }]),
  ).toEqual({
    phases: [{ id: 'p9', name: 'X Street', movements: [] }],
  })
})

// --- rotationStepText --------------------------------------------------------

it('reads the MOVE step as one approach, never two streets', () => {
  const phase: Phase = {
    name: 'Northbound',
    green_s: 21,
    left_turns: 'permitted',
    movements: [['201', '-202']],
  }
  expect(rotationStepText(phase)).toBe('Let Northbound traffic go')
  expect(ROTATION_HOLD_TEXT).toBe('Hold all other approaches')
})

it('does not print a blank phase name', () => {
  expect(rotationStepText({ name: '  ' })).toBe('Let this approach traffic go')
})
