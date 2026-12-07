import { expect, it } from 'vitest'

import type { Edge } from '../api/types'
import {
  approachMarkers,
  edgeMidpoint,
  LANE_COLORS,
  LANE_LEGEND,
  laneColor,
  shapeBounds,
  TURN_LABEL_COLORS,
  turnLabelColor,
  type LonLat,
} from './networkView'

// All shapes below are `[lon, lat]` pairs, exactly as `Edge.shape` in the
// contract. Expected values are hand-computed in the comments, not copied
// from a run of the implementation.

it('bounds a known shape set', () => {
  const shapes: LonLat[][] = [
    // lon 121.0475..121.0485, lat 14.4093..14.4103
    [
      [121.0475, 14.4093],
      [121.0485, 14.4103],
    ],
    // lon 121.046..121.049, lat 14.4079..14.4100
    [
      [121.046, 14.41],
      [121.049, 14.4079],
    ],
  ]

  expect(shapeBounds(shapes)).toEqual({
    minLat: 14.4079,
    maxLat: 14.4103,
    minLon: 121.046,
    maxLon: 121.049,
  })
})

it('returns null bounds for no shapes and for shapes without vertices', () => {
  // Nothing to fit → the map must keep its default view.
  expect(shapeBounds([])).toBeNull()
  expect(shapeBounds([[], []])).toBeNull()
})

it('finds the midpoint of a 2-point polyline', () => {
  // One vertical segment from lat 14.0 to 14.01; half-way is 14.005,
  // lon unchanged at 121.0.
  const shape: LonLat[] = [
    [121.0, 14.0],
    [121.0, 14.01],
  ]
  const midpoint = edgeMidpoint(shape)

  expect(midpoint).not.toBeNull()
  expect(midpoint![0]).toBeCloseTo(121.0, 10)
  expect(midpoint![1]).toBeCloseTo(14.005, 10)
})

it('walks half the polyline length, not the middle vertex', () => {
  // Segments: [0,0]→[0.002,0] has length 0.002;
  //           [0.002,0]→[0.002,0.004] has length 0.004.
  // Total 0.006, half 0.003 → 0.001 into segment 2 (t = 0.25),
  // so the midpoint is lon 0.002, lat 0 + 0.004*0.25 = 0.001.
  // The middle *vertex* would be [0.002, 0] — the lat 0 vs 0.001 check
  // proves the segment walk is the one being used.
  const shape: LonLat[] = [
    [0, 0],
    [0.002, 0],
    [0.002, 0.004],
  ]
  const midpoint = edgeMidpoint(shape)

  expect(midpoint).not.toBeNull()
  expect(midpoint![0]).toBeCloseTo(0.002, 10)
  expect(midpoint![1]).toBeCloseTo(0.001, 10)
  expect(midpoint).not.toEqual(shape[1])
})

it('returns null for an empty shape and the point for a 1-point shape', () => {
  expect(edgeMidpoint([])).toBeNull()
  expect(edgeMidpoint([[121.0, 14.0]])).toEqual([121.0, 14.0])
})

it('maps lane counts onto three colours', () => {
  expect(laneColor(1)).toBe(LANE_COLORS.one)
  expect(laneColor(2)).toBe(LANE_COLORS.two)
  expect(laneColor(3)).toBe(LANE_COLORS.threePlus)
  expect(laneColor(8)).toBe(LANE_COLORS.threePlus)

  // The legend must use the same constants as the polylines.
  expect(LANE_LEGEND.map((row) => row.color)).toEqual([
    laneColor(1),
    laneColor(2),
    laneColor(3),
  ])
})

it('gives L, T and R distinct colours and falls back for anything else', () => {
  const left = turnLabelColor('L')
  const through = turnLabelColor('T')
  const right = turnLabelColor('R')

  expect(new Set([left, through, right]).size).toBe(3)
  expect(left).toBe(TURN_LABEL_COLORS.L)
  expect(turnLabelColor('r')).toBe(TURN_LABEL_COLORS.R)
  expect(turnLabelColor('U')).not.toBe(left)
  expect(turnLabelColor('')).toBe('#4b5563')
})

it('pairs only labeled edges with their midpoint', () => {
  const labeled = edge({
    id: 'e1',
    label: 'N',
    shape: [
      [0, 0],
      [0, 0.01],
    ],
  })
  const unlabeled = edge({
    id: 'e2',
    shape: [
      [1, 1],
      [1, 1.01],
    ],
  })

  const markers = approachMarkers([labeled, unlabeled])

  expect(markers).toHaveLength(1)
  expect(markers[0].label).toBe('N')
  expect(markers[0].edge.id).toBe('e1')
  expect(markers[0].position[1]).toBeCloseTo(0.005, 10)
})

/** Minimal `Edge` for the helpers under test; defaults are arbitrary. */
function edge(overrides: Partial<Edge> & { id: string; shape: LonLat[] }): Edge {
  return {
    from_junction: 'j_in',
    to_junction: 'j_out',
    name: '',
    lane_count: 2,
    speed_kmh: 30,
    one_way: false,
    lanes: [],
    ...overrides,
  }
}
