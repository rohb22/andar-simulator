import type { PlanOutput } from '../api/types'
import { ROTATION_HOLD_TEXT, rotationStepText } from '../lib/phaseView'
import {
  comparedWithText,
  planWhyText,
  rotationClock,
  timingBadge,
  verdictBanner,
} from '../lib/plansView'

function wholeSeconds(value: number): string {
  return String(Math.round(value))
}

interface OperationalPlanCardProps {
  plan: PlanOutput
}

/** Turns the structured timing plan into a field-ready rotation. */
export default function OperationalPlanCard({ plan }: OperationalPlanCardProps) {
  const scoreImproved = plan.after.score < plan.before.score
  const validated = plan.validation.status === 'matches'
  const readyForTrial = scoreImproved && validated
  const clearance = plan.plan.yellow_s + plan.plan.all_red_s
  const endTime = plan.window.split('-')[1] ?? plan.window
  const clocks = rotationClock(plan.window, plan.plan.phases, clearance)
  const badge = timingBadge(plan.constraints)
  const why = planWhyText(plan.text)
  const verdict = verdictBanner(plan.recommendation)
  const compared = comparedWithText(plan.baseline)
  const keepCurrent = plan.recommendation?.kind === 'keep_current'
  const notFeasible = plan.recommendation?.kind === 'not_feasible'

  return (
    <article className="operational-plan-card" aria-label={plan.period_label}>
      <header className="operational-plan-header">
        <div>
          <h3>{plan.period_label}</h3>
          <span className="plan-time">{plan.window}</span>
        </div>
        <div className="cycle-line">
          <strong className="cycle-total">{wholeSeconds(plan.plan.cycle_s)} sec rotation</strong>
          {badge === null ? null : (
            <span className={badge.className}>{badge.text}</span>
          )}
        </div>
      </header>

      {compared === null ? null : (
        <p className="compared-with">{compared}</p>
      )}

      {verdict === null ? null : (
        <div className={verdict.className} role="status">
          <strong>{verdict.label}</strong>
          <p>{verdict.text}</p>
        </div>
      )}

      {notFeasible ? (
        <p className="verdict-explanation">
          No rotation can be produced for this period. Keep the current control
          or change the junction as described above.
        </p>
      ) : null}

      {why === null ? null : <p className="plan-why">{why}</p>}

      {notFeasible ? null : (
        <>
          {keepCurrent ? (
            <div className="rotation-warning" role="note">
              <strong>Not recommended</strong>
              <span>Show this rotation only if the current control cannot stay.</span>
            </div>
          ) : null}

          <div className="field-callout">
            <strong>Follow this rotation</strong>
            <span>Use a timer. Complete each row from top to bottom.</span>
          </div>

          <div className="enforcer-sequence">
            {plan.plan.phases.map((phase, index) => {
              const clock = clocks?.[index] ?? null
              return (
                <div className="rotation-stage" key={`${phase.name}:${index}`}>
                  <div className="enforcer-step">
                    <span className="step-number">{index + 1}</span>
                    <div className="step-action">
                      <span className="action-label move-label">MOVE</span>
                      <strong>{rotationStepText(phase)}</strong>
                      <small>{ROTATION_HOLD_TEXT}</small>
                    </div>
                    <div className="step-timing">
                      <strong className="step-timer">
                        {wholeSeconds(phase.green_s)} sec
                      </strong>
                      {clock === null ? null : (
                        <small className="step-clock">
                          {clock.start} → {clock.end}
                        </small>
                      )}
                    </div>
                  </div>
                  <div className="clearance-row">
                    <span className="clearance-dot" aria-hidden="true" />
                    <span><strong>CLEAR</strong> · Stop everyone and clear the intersection</span>
                    <strong>{wholeSeconds(clearance)} sec</strong>
                  </div>
                </div>
              )
            })}
          </div>

          <div className="rotation-repeat">
            <span className="repeat-icon" aria-hidden="true">↻</span>
            <div>
              <strong>Repeat from step 1</strong>
              <span>Continue this rotation until {endTime}.</span>
            </div>
          </div>

          <p className={readyForTrial ? 'plan-check passed' : 'plan-check review'}>
            <strong>{readyForTrial ? 'Simulation check passed.' : 'Review before field use.'}</strong>{' '}
            {readyForTrial
              ? `Average delay changed from ${wholeSeconds(plan.before.avg_delay_s)} to ${wholeSeconds(plan.after.avg_delay_s)} seconds.`
              : `This rotation increased simulated delay from ${wholeSeconds(plan.before.avg_delay_s)} to ${wholeSeconds(plan.after.avg_delay_s)} seconds.`}
          </p>
        </>
      )}

      <details className="plan-technical">
        <summary>Data used for this rotation</summary>
        <div className="plan-summary">
          <div>
            <span>Current delay</span>
            <strong>{wholeSeconds(plan.before.avg_delay_s)} sec</strong>
          </div>
          <div>
            <span>Rotation delay</span>
            <strong>{wholeSeconds(plan.after.avg_delay_s)} sec</strong>
          </div>
          <div>
            <span>Traffic count match</span>
            <strong>{validated ? 'Passed' : 'Needs review'}</strong>
          </div>
        </div>
        <p>
          Demand source: <strong>{plan.demand_basis}</strong>
        </p>
        {plan.assumptions.length > 0 ? (
          <ul>
            {plan.assumptions.map((assumption, index) => (
              <li key={`${assumption.kind}:${index}`}>{assumption.detail}</li>
            ))}
          </ul>
        ) : null}
      </details>
    </article>
  )
}
