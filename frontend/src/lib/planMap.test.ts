import { expect, it } from 'vitest'

import type { Edge, IntersectionDoc, NetworkGeometry } from '../api/types'
import { buildPlanMap } from './planMap'

function edge(overrides: Partial<Edge> & { id: string; shape: [number, number][] }): Edge {
  return {
    from_junction: 'A',
    to_junction: 'J1',
    name: '',
    lane_count: 1,
    speed_kmh: 30,
    one_way: true,
    lanes: [],
    ...overrides,
  }
}

function network(edges: Edge[]): NetworkGeometry {
  return {
    junctions: [{ id: 'J1', type: 'priority', lon: 121.0, lat: 14.0 }],
    edges,
    turns: [],
    junction_id: 'J1',
    network_version: 1,
    warnings: [],
  }
}

const DOC: IntersectionDoc = {
  center_junctions: ['J1'],
  edges: {
    '201': { name: 'North Road', role: 'entering' },
    '-201': { name: 'North Road', role: 'exiting' },
  },
  phase_order: ['201'],
}

it('draws kept arms and places the saved street name on the schema', () => {
  const map = buildPlanMap(
    network([
      edge({
        id: '201',
        from_junction: 'A',
        to_junction: 'J1',
        name: 'OSM name',
        shape: [
          [121.0, 14.01],
          [121.0, 14.0],
        ],
      }),
      edge({
        id: '-201',
        from_junction: 'J1',
        to_junction: 'A',
        name: 'OSM name',
        shape: [
          [121.0, 14.0],
          [121.0, 14.01],
        ],
      }),
      edge({
        id: 'ghost',
        from_junction: 'B',
        to_junction: 'C',
        name: 'Elsewhere',
        shape: [
          [122.0, 15.0],
          [122.1, 15.0],
        ],
      }),
    ]),
    DOC,
  )

  expect(map.edges.map((entry) => entry.id).sort()).toEqual(['-201', '201'])
  expect(map.labels).toHaveLength(1)
  expect(map.labels[0].text).toBe('North Road')
  expect(map.centres).toHaveLength(1)
  expect(map.viewBox.startsWith('0 0 ')).toBe(true)
})

it('returns an empty schematic rather than NaN when there is nothing to draw', () => {
  const map = buildPlanMap(network([]), null)

  expect(map.edges).toEqual([])
  expect(map.labels).toEqual([])
  expect(map.viewBox).toBe('0 0 620 300')
})
