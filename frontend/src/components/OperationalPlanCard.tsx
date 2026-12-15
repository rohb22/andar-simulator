import { Fragment } from 'react'

import type { PlanOutput } from '../api/types'
import { ROTATION_HOLD_TEXT, rotationStepText } from '../lib/phaseView'
import { rotationClock } from '../lib/plansView'

interface OperationalPlanCardProps {
  plan: PlanOutput
  /** Local desktop only: open this period in the SUMO GUI. */
  onPlay?: () => void
  playing?: boolean
}

function wholeSeconds(value: number): string {
  return String(Math.round(value))
}

/**
 * One period's field rotation, presented as a plain document.
 *
 * The operator needs four things: when the period runs, how long the rotation
 * lasts, what to do each step, and the clock interval for each move. Verdict
 * banners, baseline comparisons, "why" sentences and technical detail are
 * deliberately absent: the tool's job is to output the best rotation it can,
 * not to explain an alternative control the project does not have.
 */
export default function OperationalPlanCard({
  plan,
  onPlay,
  playing = false,
}: OperationalPlanCardProps) {
  const clearance = plan.plan.yellow_s + plan.plan.all_red_s
  const endTime = plan.window.split('-')[1] ?? plan.window
  const clocks = rotationClock(plan.window, plan.plan.phases, clearance)
  const notFeasible = plan.recommendation?.kind === 'not_feasible'

  return (
    <article className="operational-plan-card" aria-label={plan.period_label}>
      <header className="operational-plan-header">
        <div>
          <h3>{plan.period_label}</h3>
          <span className="plan-time">{plan.window}</span>
        </div>
        {notFeasible ? null : (
          <strong className="cycle-total">
            {wholeSeconds(plan.plan.cycle_s)} sec rotation
          </strong>
        )}
      </header>

      {notFeasible ? (
        <p className="plan-no-rotation">
          No rotation can be produced for this period. The demand is above what
          one-direction-at-a-time control can serve.
        </p>
      ) : (
        <>
          <p className="plan-delay">
            Expected average delay:{' '}
            <strong>{wholeSeconds(plan.after.avg_delay_s)} seconds</strong>{' '}
            <span className="muted">(simulated)</span>
          </p>

          <div className="rotation-table-wrap">
            <table className="rotation-table">
              <thead>
                <tr>
                  <th scope="col">Step</th>
                  <th scope="col">What to do</th>
                  <th scope="col">Hold</th>
                  <th scope="col">Clock</th>
                </tr>
              </thead>
              <tbody>
                {plan.plan.phases.map((phase, index) => {
                  const clock = clocks?.[index] ?? null
                  return (
                    <Fragment key={`${phase.name}:${index}`}>
                      <tr>
                        <td className="rotation-step-number">{index + 1}</td>
                        <td>
                          <strong>{rotationStepText(phase)}</strong>
                          <span className="rotation-detail">
                            {ROTATION_HOLD_TEXT} · all turns allowed
                          </span>
                        </td>
                        <td className="rotation-hold">
                          {wholeSeconds(phase.green_s)} sec
                        </td>
                        <td className="rotation-clock">
                          {clock === null
                            ? '—'
                            : `${clock.start} → ${clock.end}`}
                        </td>
                      </tr>
                      <tr className="rotation-clear">
                        <td />
                        <td>
                          <strong>Stop everyone and clear the intersection</strong>
                          <span className="rotation-detail">
                            All approaches hold
                          </span>
                        </td>
                        <td className="rotation-hold">
                          {wholeSeconds(clearance)} sec
                        </td>
                        <td className="rotation-clock">—</td>
                      </tr>
                    </Fragment>
                  )
                })}
              </tbody>
            </table>
          </div>

          <p className="rotation-repeat-line">
            Repeat from step 1 until {endTime}.
          </p>
        </>
      )}

      {onPlay === undefined ? null : (
        <div className="plan-actions">
          <button
            type="button"
            className="button-secondary"
            onClick={onPlay}
            disabled={playing}
          >
            {playing ? 'Opening SUMO…' : 'Play simulation'}
          </button>
          <span className="muted">
            Opens the native SUMO simulation window for this period.
          </span>
        </div>
      )}
    </article>
  )
}
