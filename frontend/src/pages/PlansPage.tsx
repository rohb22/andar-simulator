/**
 * The Plans tab (Task 4.7): the latest recommendation per period, rendered
 * exactly as the backend wrote it, plus the printable export.
 *
 * The rule that drives this page (AGENTS.md §9): the plan `text` is the
 * human-executable recommendation — for a signalized junction the controller
 * timing, for an unsignalized one the enforcer's hold instructions. It is
 * rendered preformatted in a `<pre>` and never reworded, reordered or
 * recomposed in the browser. The `Expected: … (simulated)`, `Validation:` and
 * `Objective:` lines are part of that text, so they are not duplicated here.
 *
 * The printable export is the browser's own print dialog ("Print / Save as
 * PDF"); `print.css` hides the app chrome and paginates the cards. No PDF
 * library (AGENTS.md §9).
 */

import { useEffect, useMemo, useState } from 'react'

import { ApiError, getPlans } from '../api/client'
import type { PlanOutput, PlansResponse } from '../api/types'
import ErrorNote from '../components/ErrorNote'
import {
  assumedLines,
  badgeLabel,
  cycleChip,
  improvementRows,
  planCards,
} from '../lib/plansView'
import '../print.css'

interface PlansPageProps {
  projectId: string
}

/** One period card: the plan text first, the structured metadata after it. */
function PlanCard({ plan }: { plan: PlanOutput }) {
  const chip = cycleChip(plan.plan)
  const assumed = assumedLines(plan.assumptions)
  const deltas = improvementRows(plan.improvement)

  return (
    <article className="card plan-card" aria-label={plan.period_label}>
      <div className="page-heading plan-card-heading">
        <h3>
          {plan.period_label} <code>{plan.window}</code>
        </h3>
        <span className="badge">{badgeLabel(plan.kind)}</span>
      </div>

      <p className="plan-meta muted">
        window <code>{plan.window}</code> · cycle source{' '}
        <span className={chip.className}>{chip.text}</span>
      </p>

      {/* Byte-exact: the enforcer instructions are the backend's `text`. */}
      <pre className="plan-text">{plan.text}</pre>

      <section className="plan-details" aria-label="Plan metadata">
        <p>
          demand basis: <strong>{plan.demand_basis}</strong>
        </p>

        {assumed.length === 0 ? (
          <p className="muted">
            No assumed demand values — the upload carried its own split.
          </p>
        ) : (
          <ul className="assumed-lines">
            {assumed.map((line, index) => (
              <li key={`${index}:${line}`}>{line}</li>
            ))}
          </ul>
        )}

        <p className="plan-deltas muted">
          improvement (after − before):{' '}
          {deltas.map((row) => `${row.label} ${row.value}`).join(' · ')}
        </p>
      </section>
    </article>
  )
}

export default function PlansPage({ projectId }: PlansPageProps) {
  const [response, setResponse] = useState<PlansResponse | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [error, setError] = useState<unknown>(null)

  useEffect(() => {
    if (projectId === '') return
    let cancelled = false

    setResponse(null)
    setLoaded(false)
    setError(null)

    getPlans(projectId)
      .then((body) => {
        if (cancelled) return
        setResponse(body)
        setLoaded(true)
      })
      .catch((cause: unknown) => {
        if (cancelled) return
        setError(cause)
        setLoaded(true)
      })

    return () => {
      cancelled = true
    }
  }, [projectId])

  const cards = useMemo(
    () => (response === null ? [] : planCards(response.plans)),
    [response],
  )

  // docs/api.md: 404 until an optimization has run. That is a normal state of a
  // new project, not an error — say so and point at the Run tab.
  const notRunYet = error instanceof ApiError && error.code === 'NOT_FOUND'

  return (
    <section
      className="card tab-panel plans-page"
      role="tabpanel"
      aria-label="Plans"
    >
      <div className="page-heading">
        <h2>Plans</h2>
        {cards.length > 0 ? (
          <button
            type="button"
            className="print-button"
            onClick={() => window.print()}
          >
            Print / Save as PDF
          </button>
        ) : null}
      </div>

      <p className="muted plans-hint">
        The recommended scheme per period, exactly as the backend wrote it:
        controller timing for a signalized junction, or a hand-held enforcer plan
        for an unsignalized one. The plan text is never reworded in the browser.
      </p>

      {response !== null ? (
        <div className="simulated-banner" role="note">
          <strong>{response.note}</strong>
        </div>
      ) : null}

      {!loaded ? <p className="muted">Loading the plans…</p> : null}

      {notRunYet ? (
        <div className="note" role="status">
          <p>
            <strong>No plans to show.</strong> The API answered:{' '}
            <code>&ldquo;{(error as ApiError).message}&rdquo;</code>
          </p>
          <p>
            Run the optimizer in the <strong>Run &amp; results</strong> tab, then
            come back here for the recommended plan and its printable export.
          </p>
        </div>
      ) : null}

      {error !== null && !notRunYet ? (
        <ErrorNote error={error} title="Could not load the plans" />
      ) : null}

      {response !== null && cards.length === 0 ? (
        <p className="note" role="status">
          The latest optimization run produced no plans — every requested period
          had no complete data. See the <strong>Run &amp; results</strong> tab.
        </p>
      ) : null}

      {cards.map((plan) => (
        <PlanCard key={plan.period_id} plan={plan} />
      ))}
    </section>
  )
}
