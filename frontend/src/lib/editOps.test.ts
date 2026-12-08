import { expect, it } from 'vitest'

import type { EditOp, JunctionType } from '../api/types'
import {
  addOp,
  isJunctionType,
  junctionTypeLabel,
  opContext,
  opsEqual,
  opsForEdge,
  removeOp,
  sameOp,
  summarizeOp,
  summarizeOps,
  validateOpsLocally,
  type OpContext,
} from './editOps'

// Hand-written ops, exactly as docs/api.md spells them. Expected strings are
// written out in the assertions, not derived from a run of the implementation.

const LANE_201: EditOp = { op: 'set_lane_count', edge_id: '201', count: 2 }
const SPEED_201: EditOp = { op: 'set_speed', edge_id: '201', speed_kmh: 40 }
const ONE_WAY_202: EditOp = { op: 'toggle_one_way', edge_id: '202' }
const BAN_TURN: EditOp = {
  op: 'set_turn_permission',
  from_edge: '201',
  to_edge: '-202',
  allowed: false,
}
const JUNCTION_PRIORITY: EditOp = {
  op: 'set_junction_type',
  junction_id: 'J1',
  jtype: 'priority',
}

const CONTEXT: OpContext = {
  edgeIds: new Set(['201', '202', '-202']),
  junctionIds: new Set(['J1']),
}

// --- addOp -------------------------------------------------------------------

it('appends a new op and returns a new array', () => {
  const start: EditOp[] = [LANE_201]
  const result = addOp(start, SPEED_201)

  expect(result).toEqual([LANE_201, SPEED_201])
  // Purity: the input list is untouched.
  expect(start).toEqual([LANE_201])
  expect(result).not.toBe(start)
})

it('dedupes an identical op even when the object is a different instance', () => {
  const start = [LANE_201]
  const copy: EditOp = { op: 'set_lane_count', edge_id: '201', count: 2 }
  const result = addOp(start, copy)

  expect(result).toHaveLength(1)
  expect(result).not.toBe(start)
})

it('keeps both ops when only one field differs', () => {
  const threeLanes: EditOp = { op: 'set_lane_count', edge_id: '201', count: 3 }
  const result = addOp([LANE_201], threeLanes)

  expect(result).toHaveLength(2)
  expect(sameOp(result[0], result[1])).toBe(false)
})

// --- removeOp ----------------------------------------------------------------

it('removes the op at the given index without mutating the input', () => {
  const start = [LANE_201, SPEED_201, ONE_WAY_202]
  const result = removeOp(start, 1)

  expect(result).toEqual([LANE_201, ONE_WAY_202])
  expect(start).toEqual([LANE_201, SPEED_201, ONE_WAY_202])
})

it('returns a copy unchanged for an out-of-range index', () => {
  const start = [LANE_201]

  expect(removeOp(start, 4)).toEqual([LANE_201])
  expect(removeOp(start, -1)).toEqual([LANE_201])
  expect(removeOp([], 0)).toEqual([])
})

// --- opsForEdge --------------------------------------------------------------

it('filters the staged ops down to one edge', () => {
  const list = [LANE_201, BAN_TURN, SPEED_201, ONE_WAY_202, JUNCTION_PRIORITY]

  // Turn and junction ops are not edge ops, even when they mention edge 201.
  expect(opsForEdge(list, '201')).toEqual([LANE_201, SPEED_201])
  expect(opsForEdge(list, '202')).toEqual([ONE_WAY_202])
  expect(opsForEdge(list, '404')).toEqual([])
})

// --- summarizeOps ------------------------------------------------------------

it('summarizes every op as one plain line', () => {
  expect(summarizeOp(LANE_201)).toBe('edge 201 → 2 lanes')
  expect(
    summarizeOp({ op: 'set_lane_count', edge_id: '201', count: 1 }),
  ).toBe('edge 201 → 1 lane')
  expect(summarizeOp(SPEED_201)).toBe('edge 201 → 40 km/h')
  expect(
    summarizeOp({ op: 'set_speed', edge_id: '201', speed_kmh: 40.5 }),
  ).toBe('edge 201 → 40.5 km/h')
  expect(summarizeOp(ONE_WAY_202)).toBe('edge 202 → toggle one-way')
  expect(summarizeOp(BAN_TURN)).toBe('ban 201 → -202')
  expect(
    summarizeOp({
      op: 'set_turn_permission',
      from_edge: '201',
      to_edge: '-202',
      allowed: true,
    }),
  ).toBe('re-allow 201 → -202')
  expect(summarizeOp(JUNCTION_PRIORITY)).toBe(
    'junction J1 → Give-way rules — no signal (map default)',
  )
})

it('keeps the list order in summarizeOps', () => {
  expect(summarizeOps([BAN_TURN, LANE_201, JUNCTION_PRIORITY])).toEqual([
    'ban 201 → -202',
    'edge 201 → 2 lanes',
    'junction J1 → Give-way rules — no signal (map default)',
  ])
})

it('never shows the raw SUMO word "priority" as a junction label', () => {
  expect(junctionTypeLabel('priority')).not.toContain('priority')
  expect(junctionTypeLabel('unregulated')).toContain('no signal or officer')
  expect(junctionTypeLabel('traffic_light')).toContain('traffic lights')
  expect(junctionTypeLabel('something_else')).toBe('something_else')
})

// --- opsEqual ----------------------------------------------------------------

it('compares ordered lists by content, not by object identity', () => {
  const sameContent: EditOp = { op: 'set_lane_count', edge_id: '201', count: 2 }

  expect(opsEqual([LANE_201], [sameContent])).toBe(true)
  expect(opsEqual([LANE_201, SPEED_201], [SPEED_201, LANE_201])).toBe(false)
  expect(opsEqual([], [])).toBe(true)
})

// --- validateOpsLocally ------------------------------------------------------

it('accepts a valid list', () => {
  expect(
    validateOpsLocally(
      [LANE_201, SPEED_201, ONE_WAY_202, BAN_TURN, JUNCTION_PRIORITY],
      CONTEXT,
    ),
  ).toEqual([])
})

it('rejects a lane count outside 1..8', () => {
  const messages = validateOpsLocally(
    [{ op: 'set_lane_count', edge_id: '201', count: 9 }],
    CONTEXT,
  )

  expect(messages).toHaveLength(1)
  expect(messages[0]).toContain('edge 201')
  expect(messages[0]).toContain('1..8')
  expect(messages[0]).toContain('9')
})

it('rejects a non-integer lane count', () => {
  const messages = validateOpsLocally(
    [{ op: 'set_lane_count', edge_id: '201', count: 2.5 }],
    CONTEXT,
  )

  expect(messages).toHaveLength(1)
  expect(messages[0]).toContain('whole number')
})

it('rejects a speed outside 5..100', () => {
  const messages = validateOpsLocally(
    [{ op: 'set_speed', edge_id: '201', speed_kmh: 200 }],
    CONTEXT,
  )

  expect(messages).toHaveLength(1)
  expect(messages[0]).toContain('5..100')
  expect(messages[0]).toContain('200')
})

it('rejects a junction type outside the three allowed values', () => {
  const messages = validateOpsLocally(
    [
      {
        op: 'set_junction_type',
        junction_id: 'J1',
        jtype: 'roundabout' as JunctionType,
      },
    ],
    CONTEXT,
  )

  expect(messages).toHaveLength(1)
  expect(messages[0]).toContain('roundabout')
})

it('rejects a ban naming an edge the network does not have', () => {
  const messages = validateOpsLocally(
    [
      {
        op: 'set_turn_permission',
        from_edge: '201',
        to_edge: '999',
        allowed: false,
      },
    ],
    CONTEXT,
  )

  expect(messages).toHaveLength(1)
  expect(messages[0]).toContain('999')
  expect(messages[0]).toContain('not in the network')
})

// --- opContext / isJunctionType ---------------------------------------------

it('builds the id context from a network response', () => {
  // Only the two id sets are read, so the geometry fields do not matter here.
  const context = opContext({
    junctions: [{ id: 'J1', type: 'traffic_light', lon: 0, lat: 0 }],
    edges: [],
    turns: [],
    junction_id: 'J1',
    network_version: 1,
  })

  expect(context.junctionIds.has('J1')).toBe(true)
  expect(context.edgeIds.size).toBe(0)
})

it('guards the three allowed junction types', () => {
  expect(isJunctionType('traffic_light')).toBe(true)
  expect(isJunctionType('priority')).toBe(true)
  expect(isJunctionType('unregulated')).toBe(true)
  expect(isJunctionType('dead_end')).toBe(false)
})
