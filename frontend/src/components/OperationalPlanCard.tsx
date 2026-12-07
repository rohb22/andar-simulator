import type { Phase, PlanOutput } from '../api/types'

function directionName(street: Phase['street']): string {
  return street === 'NS' ? 'North–South' : 'East–West'
}

function crossingDirection(street: Phase['street']): string {
  return street === 'NS' ? 'East–West' : 'North–South'
}

function wholeSeconds(value: number): string {
  return String(Math.round(value))
}

interface OperationalPlanCardProps {
  plan: PlanOutput
}

/**
 * Operational view of a plan. The backend's exact plan text remains available
 * under technical details, but the primary view is a field-ready sequence.
 */
export default function OperationalPlanCard({ plan }: OperationalPlanCardProps) {
  const scoreImproved = plan.after.score < plan.before.score
  const validated = plan.validation.status === 'matches'
  const readyForTrial = scoreImproved && validated
  const clearance = plan.plan.yellow_s + plan.plan.all_red_s

  return (
    <article className="operational-plan-card" aria-label={plan.period_label}>
      <header className="operational-plan-header">
        <div>
          <span className="plan-time">{plan.window}</span>
          <h3>{plan.period_label}</h3>
        </div>
        <span className={readyForTrial ? 'decision-pill ready' : 'decision-pill hold'}>
          {readyForTrial ? 'Ready for field trial' : 'Keep current setup'}
        </span>
      </header>

      {readyForTrial ? (
        <>
          <div className="field-callout">
            <strong>Enforcer instructions</strong>
            <span>Repeat this {wholeSeconds(plan.plan.cycle_s)}-second sequence during this period.</span>
          </div>
          <div className="enforcer-sequence">
            {plan.plan.phases.map((phase, index) => (
              <div className="enforcer-step" key={`${phase.street}:${index}`}>
                <span className="step-number">{index + 1}</span>
                <div className="step-action">
                  <span className="action-label">STOP</span>
                  <strong>{directionName(phase.street)} traffic</strong>
                  <small>
                    Let {crossingDirection(phase.street)} move
                    {phase.left_turns === 'permitted' ? ' · Left turns allowed' : ''}
                  </small>
                </div>
                <strong className="step-timer">{wholeSeconds(phase.green_s)} sec</strong>
              </div>
            ))}
            <div className="enforcer-step clearance-step">
              <span className="step-number">{plan.plan.phases.length + 1}</span>
              <div className="step-action">
                <span className="action-label">CLEAR</span>
                <strong>Stop all traffic</strong>
                <small>Make sure the intersection is empty, then repeat from step 1.</small>
              </div>
              <strong className="step-timer">{wholeSeconds(clearance)} sec</strong>
            </div>
          </div>
        </>
      ) : (
        <div className="do-not-deploy">
          <div>
            <strong>No change recommended for this period.</strong>
            <p>
              The tested timing raised average delay from{' '}
              {wholeSeconds(plan.before.avg_delay_s)} to{' '}
              {wholeSeconds(plan.after.avg_delay_s)} seconds.
            </p>
          </div>
        </div>
      )}

      <div className="plan-summary">
        <div>
          <span>Current delay</span>
          <strong>{wholeSeconds(plan.before.avg_delay_s)} sec</strong>
        </div>
        <div>
          <span>Tested delay</span>
          <strong>{wholeSeconds(plan.after.avg_delay_s)} sec</strong>
        </div>
        <div>
          <span>Count check</span>
          <strong>{validated ? 'Passed' : 'Needs review'}</strong>
        </div>
      </div>

      <details className="plan-technical">
        <summary>Technical details</summary>
        <pre>{plan.text}</pre>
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
