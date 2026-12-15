import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it } from 'vitest'

import type { AnimationResponse } from '../api/types'
import SimulationPlayer from './SimulationPlayer'

const ANIMATION: AnimationResponse = {
  period_id: 'am_peak',
  period_label: 'AM Peak',
  window: '07:00-09:00',
  duration_s: 180,
  sample_s: 2,
  bounds: { minX: 0, minY: 0, maxX: 100, maxY: 100 },
  types: ['car', 'bus'],
  edges: [
    {
      id: '201',
      points: [
        [0, 0],
        [100, 100],
      ],
    },
  ],
  frames: [{ t: 0, vehicles: [[10, 10, 90, 0]] }],
}

it('shows the in-app player controls, title and vehicle legend', () => {
  const html = renderToStaticMarkup(
    <SimulationPlayer animation={ANIMATION} onClose={() => undefined} />,
  )

  expect(html).toContain('AM Peak — simulation')
  expect(html).toContain('Simulation playback')
  expect(html).toContain('Recorded after warm-up')
  expect(html).toContain('car')
  expect(html).toContain('bus')
  expect(html).toContain('Close')
})
