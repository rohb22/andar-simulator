import { expect, it } from 'vitest'

import type { IntersectionDoc } from '../api/types'
import {
  ARM_MODE_ARROWS,
  buildArmGroups,
  largestJunction,
  pairKey,
  savePayload,
  setArmMode,
  setArmName,
  toggleCenter,
} from './intersectionView'

// Expected values are written from docs/tasks/addendum-curation.md C.4 and
// docs/api.md, not derived from a run of the code.

const EDGES = [
  { id: '201', from_junction: 'a', to_junction: '1' },
  { id: '-201', from_junction: '1', to_junction: 'a' },
  { id: '202', from_junction: 'b', to_junction: '1' },
  { id: '-202', from_junction: '1', to_junction: 'b' },
]

function document(): IntersectionDoc {
  return {
    center_junctions: ['1'],
    edges: {
      '201': { name: 'X Street', role: 'entering' },
      '-201': { name: 'X Street', role: 'exiting' },
      '202': { name: null, role: 'entering' },
      '-202': { name: null, role: 'exiting' },
    },
    phase_order: [],
  }
}

// --- pairing and grouping ----------------------------------------------------

it('groups forward and reverse edges into one street pair', () => {
  expect(pairKey('-201')).toBe('201')
  expect(pairKey('201')).toBe('201')

  const { groups } = buildArmGroups(EDGES, document(), ['1'])
  expect(groups.map((group) => group.pair)).toEqual(['201', '202'])
  expect(groups[0].ids.sort()).toEqual(['-201', '201'])
  expect(groups[0].entering).toEqual(['201'])
  expect(groups[0].exiting).toEqual(['-201'])
})

it('treats a two-way pair as one two-way row with a ⇄ arrow', () => {
  const { groups } = buildArmGroups(EDGES, document(), ['1'])
  expect(groups[0].name).toBe('X Street')
  expect(groups[0].mode).toBe('two-way')
  expect(ARM_MODE_ARROWS[groups[0].mode]).toBe('⇄')
})

it('hides internal edges (both endpoints in the centre)', () => {
  const edges = [...EDGES, { id: '900', from_junction: '1', to_junction: '2' }]
  const { groups, internal } = buildArmGroups(edges, document(), ['1', '2'])
  expect(internal).toEqual(['900'])
  expect(groups.flatMap((group) => group.ids)).not.toContain('900')
})

it('derives the direction default for an edge the document does not name', () => {
  const doc: IntersectionDoc = { center_junctions: ['1'], edges: {}, phase_order: [] }
  const { groups } = buildArmGroups(EDGES, doc, ['1'])
  expect(groups[0].mode).toBe('two-way')
  expect(groups[0].roles).toEqual({ '201': 'entering', '-201': 'exiting' })
})

// --- role <-> edges mapping --------------------------------------------------

it('maps two-way to entering + exiting kept', () => {
  const start = document()
  const { groups } = buildArmGroups(EDGES, start, ['1'])
  const next = setArmMode(start, groups[0], 'two-way')
  expect(next.edges['201'].role).toBe('entering')
  expect(next.edges['-201'].role).toBe('exiting')
})

it('maps entering only to the outgoing edge excluded', () => {
  const start = document()
  const { groups } = buildArmGroups(EDGES, start, ['1'])
  const next = setArmMode(start, groups[0], 'entering')
  expect(next.edges['201'].role).toBe('entering')
  expect(next.edges['-201'].role).toBe('excluded')
})

it('maps exiting only to the incoming edge excluded', () => {
  const start = document()
  const { groups } = buildArmGroups(EDGES, start, ['1'])
  const next = setArmMode(start, groups[0], 'exiting')
  expect(next.edges['201'].role).toBe('excluded')
  expect(next.edges['-201'].role).toBe('exiting')
})

it('excludes and un-excludes both directions of a street', () => {
  const start = document()
  const { groups } = buildArmGroups(EDGES, start, ['1'])
  const excluded = setArmMode(start, groups[0], 'excluded')
  expect(excluded.edges['201'].role).toBe('excluded')
  expect(excluded.edges['-201'].role).toBe('excluded')

  const rebuilt = buildArmGroups(EDGES, excluded, ['1']).groups
  expect(rebuilt[0].mode).toBe('excluded')
  expect(ARM_MODE_ARROWS[rebuilt[0].mode]).toBe('—')

  const restored = setArmMode(excluded, rebuilt[0], 'two-way')
  expect(restored.edges['201'].role).toBe('entering')
  expect(restored.edges['-201'].role).toBe('exiting')
})

it('names every edge of the pair and clears a blank name to null', () => {
  const start = document()
  const { groups } = buildArmGroups(EDGES, start, ['1'])
  const named = setArmName(start, groups[0], '  Rizal Avenue  ')
  expect(named.edges['201'].name).toBe('  Rizal Avenue  ')
  expect(named.edges['-201'].name).toBe('  Rizal Avenue  ')

  const cleared = setArmName(named, groups[0], '   ')
  expect(cleared.edges['201'].name).toBeNull()
  expect(cleared.edges['-201'].name).toBeNull()
})

// --- save payload ------------------------------------------------------------

it('posts the full document with phase_order in displayed order', () => {
  const start = document()
  const { groups } = buildArmGroups(EDGES, start, ['1'])
  const withMode = setArmMode(start, groups[0], 'entering')
  const last = groups[1]
  const finalDoc = setArmMode(setArmName(withMode, last, 'Y Street'), last, 'excluded')
  const finalGroups = buildArmGroups(EDGES, finalDoc, ['1']).groups

  expect(savePayload(['1'], finalGroups)).toEqual({
    center_junctions: ['1'],
    edges: {
      '201': { name: 'X Street', role: 'entering' },
      '-201': { name: 'X Street', role: 'excluded' },
      '202': { name: 'Y Street', role: 'excluded' },
      '-202': { name: 'Y Street', role: 'excluded' },
    },
    phase_order: ['201'],
  })
})

// --- centre controls ---------------------------------------------------------

it('toggles a junction dot in and out of the centre', () => {
  expect(toggleCenter([], '1')).toEqual(['1'])
  expect(toggleCenter(['1'], '2')).toEqual(['1', '2'])
  expect(toggleCenter(['1', '2'], '1')).toEqual(['2'])
})

it('picks the largest junction by incoming edge count', () => {
  expect(largestJunction(EDGES)).toBe('1')
  expect(largestJunction([])).toBeNull()
})
