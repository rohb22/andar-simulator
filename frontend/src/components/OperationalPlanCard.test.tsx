import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it } from 'vitest'

import type { Metrics, PlanOutput } from '../api/types'
import OperationalPlanCard from './OperationalPlanCard'

// Expected clock labels are hand-computed: the first move runs 13 s, then
// 4 s of clearance, so the second move starts at 07:00:17.
const RECOMMENDATION_TEXT =
  'Use this rotation. Expected average delay: 38 to 24 seconds (simulated).'

function metrics(avgDelay: number): Metrics {
  return {
    avg_delay_s: avgDelay,
    avg_delay_per_approach: {},
    avg_queue_veh: 2,
    max_queue_veh: 4,
    queue_per_approach: {},
    throughput_vph: 900,
    inserted: 300,
    completed: 298,
    teleports: 0,
    collisions: 0,
    warmup_s: 300,
    eval_s: 900,
    seeds: [1, 2, 3],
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
      {
        name: 'Eastbound',
        green_s: 16,
        left_turns: 'permitted',
        movements: [['202', '-203']],
      },
    ],
    min_green_s: 7,
    max_cycle_s: 240,
  },
  text: 'Intersection: Fixture crossing\nPeriod: 07:00-09:00 (AM Peak)',
  recommendation: { kind: 'apply_rotation', text: RECOMMENDATION_TEXT },
  before: { ...metrics(38), score: 10 },
  after: { ...metrics(24), score: 5 },
  improvement: {
    delay_delta_s: -14,
    queue_delta_veh: -1,
    throughput_delta_vph: 45,
  },
  validation: { status: 'matches', level: 'turn', pct_under_5: 80, pairs: [] },
  demand_basis: 'observed (full)',
  assumptions: [],
  objective: 'min w1*avg_delay + w2*avg_queue - w3*throughput',
  weights: { w1: 1, w2: 1, w3: 0.05 },
  generated_at: '2026-12-07T00:00:00Z',
}

it('prints the clock interval of every MOVE row from the period start', () => {
  const html = renderToStaticMarkup(<OperationalPlanCard plan={PLAN} />)

  expect(html).toContain('07:00:00 → 07:00:13')
  expect(html).toContain('07:00:17 → 07:00:33')
})

it('renders the backend recommendation sentence verbatim', () => {
  const html = renderToStaticMarkup(<OperationalPlanCard plan={PLAN} />)

  expect(html).toContain(RECOMMENDATION_TEXT)
})
