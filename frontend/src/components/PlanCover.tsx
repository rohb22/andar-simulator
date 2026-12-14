import { useMemo } from 'react'

import type { IntersectionDoc, NetworkGeometry, PlanOutput } from '../api/types'
import { buildPlanMap } from '../lib/planMap'

interface PlanCoverProps {
  projectName: string | null
  plans: ReadonlyArray<PlanOutput>
  generatedAt: string | null
  network: NetworkGeometry | null
  intersection: IntersectionDoc | null
}

function wholeSeconds(value: number): string {
  return String(Math.round(value))
}

function generatedLabel(value: string | null): string {
  if (value === null) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

/**
 * The printed cover page. It is hidden on screen and only appears in the print
 * dialog, where it replaces the old app header/details fragment with the facts
 * a reader needs before the rotation tables: what this document is, which
 * intersection and periods it covers, the timing limits used, and a simple
 * road schematic.
 */
export default function PlanCover({
  projectName,
  plans,
  generatedAt,
  network,
  intersection,
}: PlanCoverProps) {
  const first = plans[0]
  const constraints = first?.constraints
  const maxCycle = constraints?.max_cycle_s ?? first?.plan.max_cycle_s
  const fixedCycle = constraints?.fixed_cycle_s ?? null
  const map = useMemo(
    () => (network === null ? null : buildPlanMap(network, intersection)),
    [network, intersection],
  )

  return (
    <section className="plan-cover" aria-label="Plan cover">
      <header className="plan-cover-title">
        <p className="plan-cover-kicker">ANDAR traffic plan</p>
        <h1>Traffic control plan</h1>
        <p className="plan-cover-project">{projectName ?? 'Intersection'}</p>
      </header>

      <dl className="plan-cover-details">
        <div>
          <dt>Prepared</dt>
          <dd>{generatedLabel(generatedAt)}</dd>
        </div>
        <div>
          <dt>Minimum hold</dt>
          <dd>
            {constraints === undefined ? '—' : `${constraints.min_hold_s} sec`}
          </dd>
        </div>
        <div>
          <dt>Maximum cycle</dt>
          <dd>{maxCycle === undefined ? '—' : `${maxCycle} sec`}</dd>
        </div>
        <div>
          <dt>Fixed cycle</dt>
          <dd>{fixedCycle === null ? 'Automatic' : `${fixedCycle} sec`}</dd>
        </div>
      </dl>

      <section className="plan-cover-periods">
        <h2>Periods in this plan</h2>
        <table>
          <thead>
            <tr>
              <th scope="col">Period</th>
              <th scope="col">Window</th>
              <th scope="col">Rotation</th>
              <th scope="col">Expected delay</th>
            </tr>
          </thead>
          <tbody>
            {plans.map((plan) => (
              <tr key={plan.period_id}>
                <td>{plan.period_label}</td>
                <td>{plan.window}</td>
                <td>{wholeSeconds(plan.plan.cycle_s)} sec</td>
                <td>{wholeSeconds(plan.after.avg_delay_s)} sec</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      {map === null || map.edges.length === 0 ? null : (
        <figure className="plan-cover-map">
          <svg viewBox={map.viewBox} role="img" aria-label="Road layout">
            {map.edges.map((edge) => (
              <polyline
                key={edge.id}
                points={edge.points}
                fill="none"
                stroke="#111"
                strokeWidth={2.4}
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            ))}
            {map.centres.map((centre) => (
              <circle
                key={centre.id}
                cx={centre.x}
                cy={centre.y}
                r={4.5}
                fill="#111"
              />
            ))}
            {map.labels.map((label) => (
              <text
                key={`${label.edgeId}:${label.text}`}
                x={label.x}
                y={label.y}
                textAnchor="middle"
                dominantBaseline="middle"
                fontSize={11}
                fontWeight={600}
                fill="#111"
                stroke="#fff"
                strokeWidth={3}
                paintOrder="stroke"
              >
                {label.text}
              </text>
            ))}
          </svg>
          <figcaption>Road layout — schematic, not to scale</figcaption>
        </figure>
      )}

      <p className="plan-cover-note">
        Simulated estimates — validate on site before field use.
      </p>
    </section>
  )
}
