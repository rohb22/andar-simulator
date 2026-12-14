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

import {
  ApiError,
  getIntersection,
  getNetwork,
  getPlans,
  playPeriod,
} from '../api/client'
import type {
  IntersectionDoc,
  NetworkGeometry,
  PlansResponse,
} from '../api/types'
import ErrorNote from '../components/ErrorNote'
import OperationalPlanCard from '../components/OperationalPlanCard'
import PlanCover from '../components/PlanCover'
import { planCards } from '../lib/plansView'
import '../print.css'

interface PlansPageProps {
  projectId: string
  /** Printed on the formal document; the page never guesses it. */
  projectName?: string | null
}

export default function PlansPage({
  projectId,
  projectName = null,
}: PlansPageProps) {
  const [response, setResponse] = useState<PlansResponse | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [error, setError] = useState<unknown>(null)
  // Cover-page material. A failed lookup leaves the cover without a map and
  // never blocks the plan tables.
  const [network, setNetwork] = useState<NetworkGeometry | null>(null)
  const [intersection, setIntersection] = useState<IntersectionDoc | null>(null)
  const [playingPeriod, setPlayingPeriod] = useState<string | null>(null)
  const [playError, setPlayError] = useState<unknown>(null)
  const [playNote, setPlayNote] = useState<string | null>(null)

  // Only the installed desktop app can open a SUMO window; the cloud build
  // never shows this control.
  const canPlay =
    typeof window !== 'undefined' &&
    (window.location.hostname === '127.0.0.1' ||
      window.location.hostname === 'localhost')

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

    getNetwork(projectId)
      .then((body) => {
        if (!cancelled) setNetwork(body)
      })
      .catch(() => {
        if (!cancelled) setNetwork(null)
      })
    getIntersection(projectId)
      .then((body) => {
        if (!cancelled) setIntersection(body.intersection)
      })
      .catch(() => {
        if (!cancelled) setIntersection(null)
      })

    return () => {
      cancelled = true
    }
  }, [projectId])

  const cards = useMemo(
    () => (response === null ? [] : planCards(response.plans)),
    [response],
  )

  async function play(periodId: string) {
    if (playingPeriod !== null) return
    setPlayingPeriod(periodId)
    setPlayError(null)
    setPlayNote(null)
    try {
      const result = await playPeriod(projectId, periodId)
      setPlayNote(result.message)
    } catch (cause) {
      setPlayError(cause)
    } finally {
      setPlayingPeriod(null)
    }
  }

  // docs/api.md: 404 until an optimization has run. That is a normal state of a
  // new project, not an error — say so and point at the Run tab.
  const notRunYet = error instanceof ApiError && error.code === 'NOT_FOUND'

  return (
    <section
      className="card tab-panel plans-page"
      role="tabpanel"
      aria-label="Plans"
    >
      {response !== null && cards.length > 0 ? (
        <PlanCover
          projectName={projectName}
          plans={cards}
          generatedAt={response.generated_at}
          network={network}
          intersection={intersection}
        />
      ) : null}

      <div className="page-heading">
        <div>
          <span className="eyebrow">Step 4 of 4</span>
          <h2>Traffic plan by period</h2>
          <p className="section-intro">
            Print or save this page as the field plan.
          </p>
        </div>
        {cards.length > 0 ? (
          <button
            type="button"
            className="print-button"
            onClick={() => window.print()}
          >
            Print or save as PDF
          </button>
        ) : null}
      </div>

      {response !== null ? (
        <p className="simulation-note">{response.note}</p>
      ) : null}

      {!loaded ? <p className="muted">Loading the plans…</p> : null}

      {notRunYet ? (
        <div className="note" role="status">
          <p>
            <strong>No plans to show.</strong> The API answered:{' '}
            <code>&ldquo;{(error as ApiError).message}&rdquo;</code>
          </p>
          <p>
            Go to <strong>Run analysis</strong> and run the analysis. The plan
            for every period will appear here.
          </p>
        </div>
      ) : null}

      {error !== null && !notRunYet ? (
        <ErrorNote error={error} title="Could not load the plans" />
      ) : null}

      {response !== null && cards.length === 0 ? (
        <p className="note" role="status">
          The latest analysis produced no plans — every requested period had no
          complete counts. See the <strong>Run &amp; results</strong> tab.
        </p>
      ) : null}

      <ErrorNote error={playError} title="Could not open the simulation" />
      {playNote !== null ? (
        <p className="note" role="status">
          {playNote}
        </p>
      ) : null}

      {cards.map((plan) => (
        <OperationalPlanCard
          key={plan.period_id}
          plan={plan}
          onPlay={canPlay ? () => void play(plan.period_id) : undefined}
          playing={playingPeriod === plan.period_id}
        />
      ))}
    </section>
  )
}
