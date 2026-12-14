import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it } from 'vitest'

import type { Metrics, NetworkGeometry, PlanOutput } from '../api/types'
import PlanCover from './PlanCover'

function metrics(avgDelay: number): Metrics {
  return {
    avg_delay_s: avgDelay,
    avg_delay_per_approach: {},
    avg_queue_veh: 1,
    max_queue_veh: 2,
    queue_per_approach: {},
    throughput_vph: 900,
    inserted: 300,
    completed: 300,
    teleports: 0,
    collisions: 0,
    warmup_s: 300,
    eval_s: 900,
    seeds: [1],
    score: 10,
    weights: { w1: 1, w2: 1, w3: 0.05 },
  }
}

const PLAN: PlanOutput = {
  period_id: 'am_peak',
  period_label: 'AM Peak',
  window: '07:00-09:00',
  kind: 'enforcer',
  plan: {
    cycle_s: 45,
    yellow_s: 3,
    all_red_s: 1,
    cycle_source: 'webster',
    phases: [
      {
        name: 'Northbound',
        green_s: 13,
        left_turns: 'permitted',
        movements: [['201', '-202']],
      },
    ],
    min_green_s: 7,
    max_cycle_s: 240,
  },
  text: '',
  recommendation: { kind: 'apply_rotation', text: 'Use this rotation.' },
  before: metrics(30),
  after: metrics(20),
  improvement: {
    delay_delta_s: -10,
    queue_delta_veh: -1,
    throughput_delta_vph: 10,
  },
  validation: { status: 'matches', level: 'approach', pct_under_5: 100, pairs: [] },
  demand_basis: 'observed totals + assumed splits',
  assumptions: [],
  objective: 'score',
  weights: { w1: 1, w2: 1, w3: 0.05 },
  generated_at: '2026-12-14T12:00:00Z',
  constraints: {
    min_hold_s: 12,
    max_cycle_s: 240,
    fixed_cycle_s: null,
    binding: [],
  },
}

const NETWORK: NetworkGeometry = {
  junctions: [{ id: 'J1', type: 'unregulated', lon: 121, lat: 14 }],
  edges: [
    {
      id: '201',
      from_junction: 'A',
      to_junction: 'J1',
      name: 'North Road',
      lane_count: 2,
      speed_kmh: 30,
      one_way: false,
      shape: [
        [121, 14.01],
        [121, 14],
      ],
      lanes: [],
    },
  ],
  turns: [],
  junction_id: 'J1',
  network_version: 1,
  warnings: [],
}

it('prints the cover facts a reader needs before the period pages', () => {
  const html = renderToStaticMarkup(
    <PlanCover
      projectName="Soldiers junction"
      plans={[PLAN]}
      generatedAt="2026-12-14T12:00:00Z"
      network={NETWORK}
      intersection={{
        center_junctions: ['J1'],
        edges: { '201': { name: 'North Road', role: 'entering' } },
        phase_order: ['201'],
      }}
    />,
  )

  expect(html).toContain('Traffic control plan')
  expect(html).toContain('Soldiers junction')
  expect(html).toContain('12 sec')
  expect(html).toContain('240 sec')
  expect(html).toContain('Automatic')
  expect(html).toContain('North Road')
  expect(html).toContain('Road layout')
})
