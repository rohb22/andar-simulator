/**
 * Read-only demo pages (Task 4.8, AGENTS.md §11): what the app shows when the
 * backend at `VITE_API_URL` is unreachable.
 *
 *   /               DemoList       — the demo projects of `/demo/index.json`
 *   /demo/:slug     DemoProjectPage — one demo project, four read-only tabs
 *
 * Route choice: `/demo/:slug` is a dedicated page, NOT the live `/p/:id` page
 * in read-only mode. The live pages fetch per-tab and own their own actions;
 * reusing them would have meant threading a demo flag through five files and
 * risking an enabled button on a dead API. The demo page instead renders the
 * SAME presentational pieces (NetworkMap, ResultsView, the plans/demand display
 * helpers) from static JSON, with every mutating control disabled and carrying
 * `title={READ_ONLY_TOOLTIP}`.
 *
 * When `/demo/index.json` is ALSO missing — the state of this repo until Phase
 * 5 generates it — the page says exactly that (`no demo projects bundled yet`)
 * and never invents a project or falls back to a blank screen.
 */

import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'

import {
  loadDemoIndex,
  loadDemoProject,
  type DemoIndex,
  type DemoProject,
} from '../api/demo'
import type { Assumption, DemandSummary, PlanOutput } from '../api/types'
import { assumptionValueText } from '../lib/demandView'
import NetworkMap from '../components/NetworkMap'
import ResultsView from '../components/ResultsView'
import { useDemoMode } from '../demo/DemoProvider'
import { coveredLabel, formatChip, formatLabel } from '../lib/demandView'
import {
  READ_ONLY_TOOLTIP,
  demoCards,
  readonlyPages,
  type DemoPageId,
  type ReadonlyPage,
} from '../lib/demoMode'
import { LANE_LEGEND } from '../lib/networkView'
import {
  assumedLines,
  badgeLabel,
  cycleChip,
  improvementRows,
  planCards,
} from '../lib/plansView'
import '../print.css'

const DEMO_INDEX_PATH = `${import.meta.env.BASE_URL}demo/index.json`

function errorMessage(error: unknown): string {
  if (error instanceof Error) return error.message
  return String(error)
}

function createdLabel(createdAt: string): string {
  const date = new Date(createdAt)
  return Number.isNaN(date.getTime()) ? createdAt : date.toLocaleString()
}

/**
 * A disabled control wrapped in a span: browsers do not fire hover events on
 * disabled buttons, so the tooltip must live on the wrapper (Task 4.8).
 */
function DisabledAction({ children }: { children: ReactNode }) {
  return (
    <span className="demo-disabled-action" title={READ_ONLY_TOOLTIP}>
      {children}
    </span>
  )
}

/** The shared "this page is read-only" strip of every demo tab. */
function ReadOnlyNote({ children }: { children: ReactNode }) {
  return (
    <div className="demo-note" role="note">
      <strong>Read-only demo.</strong> {children}
    </div>
  )
}

// --- `/` while offline -------------------------------------------------------

export default function DemoList() {
  const { apiUrl } = useDemoMode()
  const [index, setIndex] = useState<DemoIndex | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false

    loadDemoIndex()
      .then((body) => {
        if (cancelled) return
        setIndex(body)
        setLoaded(true)
      })
      .catch((cause: unknown) => {
        if (cancelled) return
        setError(errorMessage(cause))
        setLoaded(true)
      })

    return () => {
      cancelled = true
    }
  }, [])

  const cards = useMemo(() => demoCards(index), [index])

  return (
    <section>
      <div className="page-heading">
        <h1>Demo projects</h1>
        <span className="demo-tag">read-only</span>
      </div>

      <p className="muted">
        Pre-computed project snapshots bundled with the app, so the network,
        demand, results and plans stay browsable while the backend at{' '}
        <code>{apiUrl}</code> is offline. Nothing here is a live run: start the
        backend and press <strong>Retry connection</strong> to go back live.
      </p>

      {!loaded ? <p className="muted">Loading demo projects…</p> : null}

      {error !== null ? (
        <section className="card" role="alert">
          <h2>No demo projects bundled yet</h2>
          <p>
            <strong>no demo projects bundled yet</strong> — they are generated
            in Phase 5.
          </p>
          <p>
            The backend at <code>{apiUrl}</code> is unreachable, and the expected
            demo set at <code>{DEMO_INDEX_PATH}</code> is missing too, so there
            is nothing to browse right now.
          </p>
          <p className="muted">
            This is not an empty project list: the app is being honest about
            missing data rather than inventing one (AGENTS.md §2.4/§11). Start
            the backend, then press <strong>Retry connection</strong> in the
            banner above.
          </p>
          <p className="muted">{error}</p>
        </section>
      ) : null}

      {index !== null && cards.length === 0 ? (
        <p className="note" role="status">
          The demo index is bundled but lists no projects, so there is nothing to
          open.
        </p>
      ) : null}

      {cards.length > 0 ? (
        <ul className="card-list">
          {cards.map((card) => (
            <li key={card.slug} className="card">
              <h2>
                <Link to={`${card.href}?tab=network`}>{card.title}</Link>
              </h2>
              <p className="muted">
                <span className="status">{card.status}</span>
                {' · '}
                <code>{card.projectId}</code>
                {card.junctionId !== null ? (
                  <>
                    {' · junction '}
                    <code>{card.junctionId}</code>
                  </>
                ) : null}
                {card.createdAt !== '' ? (
                  <>
                    {' · created '}
                    {createdLabel(card.createdAt)}
                  </>
                ) : null}
              </p>
              <p className="muted">
                <span className="demo-tag">read-only</span> static demo data
              </p>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  )
}

// --- `/new` and `/p/:id` while offline ---------------------------------------

/** A plain answer for the live-only routes when the backend is down. */
export function DemoBlocked({ action }: { action: string }) {
  const { apiUrl } = useDemoMode()

  return (
    <section>
      <h1>Demo mode (read-only)</h1>
      <div className="note" role="status">
        <p>
          To {action} you need the backend at <code>{apiUrl}</code>. It is
          unreachable right now, so creating projects and running simulations are
          disabled.
        </p>
        <p>
          The bundled demo projects are still browsable: network, demand,
          stored results and plans, all read-only.
        </p>
        <p>
          <Link to="/">Browse the demo projects</Link> — or start the backend and
          press <strong>Retry connection</strong> in the banner above.
        </p>
      </div>
    </section>
  )
}

// --- `/demo/:slug` -----------------------------------------------------------

function isDemoPageId(
  value: string | null,
  pages: ReadonlyArray<ReadonlyPage>,
): value is DemoPageId {
  return pages.some((page) => page.id === value)
}

export function DemoProjectPage() {
  const { slug } = useParams()
  const [searchParams, setSearchParams] = useSearchParams()
  const [demo, setDemo] = useState<DemoProject | null>(null)
  const [error, setError] = useState<string | null>(null)

  // Always the offline table: this page is static JSON, never editable.
  const pages = useMemo(() => readonlyPages('offline'), [])
  const requested = searchParams.get('tab')
  const activeTab: DemoPageId = isDemoPageId(requested, pages)
    ? requested
    : 'network'

  useEffect(() => {
    const key = slug ?? ''
    if (key === '') {
      setError('no demo project slug in the URL')
      return
    }

    let cancelled = false
    setDemo(null)
    setError(null)

    loadDemoProject(key)
      .then((body) => {
        if (!cancelled) setDemo(body)
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(errorMessage(cause))
      })

    return () => {
      cancelled = true
    }
  }, [slug])

  if (error !== null) {
    return (
      <section>
        <p>
          <Link to="/">← All demo projects</Link>
        </p>
        <h1>Demo project unavailable</h1>
        <div className="note" role="alert">
          <p>
            The bundled demo project <code>{slug ?? '(none)'}</code> could not be
            loaded.
          </p>
          <p className="muted">{error}</p>
          <p>
            Demo JSON is generated in Phase 5; no placeholder data is
            substituted (AGENTS.md §2.4/§11).
          </p>
        </div>
      </section>
    )
  }

  if (demo === null) {
    return (
      <section>
        <p>
          <Link to="/">← All demo projects</Link>
        </p>
        <h1>Demo project</h1>
        <p className="muted">Loading the bundled demo project…</p>
      </section>
    )
  }

  return (
    <section>
      <p>
        <Link to="/">← All demo projects</Link>
      </p>

      <div className="page-heading">
        <h1>{demo.project.name}</h1>
        <span className="demo-tag">read-only demo</span>
      </div>

      <p className="muted">
        <span className="status">{demo.project.status}</span>
        {' · '}
        <code>{demo.project.id}</code>
        {demo.project.junction_id !== null ? (
          <>
            {' · target junction '}
            <code>{demo.project.junction_id}</code>
          </>
        ) : null}
      </p>

      <div className="tab-bar" role="tablist" aria-label="Demo project sections">
        {pages.map((page) => (
          <button
            key={page.id}
            type="button"
            role="tab"
            aria-selected={activeTab === page.id}
            onClick={() => setSearchParams({ tab: page.id })}
          >
            {page.label}
          </button>
        ))}
      </div>

      {activeTab === 'network' ? <DemoNetworkTab demo={demo} /> : null}
      {activeTab === 'demand' ? <DemoDemandTab demo={demo} /> : null}
      {activeTab === 'run' ? <DemoRunTab demo={demo} /> : null}
      {activeTab === 'plans' ? <DemoPlansTab demo={demo} /> : null}
    </section>
  )
}

// --- Network tab -------------------------------------------------------------

function DemoNetworkTab({ demo }: { demo: DemoProject }) {
  const network = demo.network
  const targetJunctionId =
    demo.project.junction_id ?? network.junction_id

  return (
    <section className="card tab-panel" role="tabpanel" aria-label="Network">
      <div className="page-heading">
        <h2>Network</h2>
        <span className="status">network v{network.network_version}</span>
      </div>

      <ReadOnlyNote>
        the map is a static snapshot. Clicks do not edit it; lane count, speed,
        one-way toggles, turn permissions and the junction type need the live
        backend.
      </ReadOnlyNote>

      <p className="muted">
        {network.edges.length} edge{network.edges.length === 1 ? '' : 's'} ·{' '}
        {network.junctions.length} junction
        {network.junctions.length === 1 ? '' : 's'} · target junction{' '}
        <code>{targetJunctionId}</code>
      </p>

      <ul className="network-legend" aria-label="Map legend">
        {LANE_LEGEND.map((row) => (
          <li key={row.label} className="legend-item">
            <span
              className="legend-swatch"
              style={{ backgroundColor: row.color }}
              aria-hidden="true"
            />
            {row.label}
          </li>
        ))}
        <li className="legend-item">
          <span className="legend-dot" aria-hidden="true" />
          target junction
        </li>
        <li className="legend-item">
          <span className="legend-badge" aria-hidden="true">
            N
          </span>
          approach (N/E/S/W at the arm midpoint)
        </li>
      </ul>

      <NetworkMap network={network} targetJunctionId={targetJunctionId} />

      <p className="muted">
        Hover an arm for its name, lanes, speed and direction. Colours encode
        lane count only; vehicles follow SUMO&rsquo;s standard lane-based model.
      </p>

      <section className="demand-section" aria-label="Editing disabled">
        <h3>Network editor — disabled in demo mode</h3>
        <p className="muted">
          The five edit operations (lane count, speed, one-way, turn permission,
          junction type) are available only against the live backend.
        </p>
        <div className="demo-actions">
          <DisabledAction>
            <button type="button" disabled>
              Apply edits
            </button>
          </DisabledAction>
          <DisabledAction>
            <button type="button" disabled>
              Restore OSM base
            </button>
          </DisabledAction>
        </div>
      </section>
    </section>
  )
}

// --- Demand tab --------------------------------------------------------------

function assumptionValuesLine(assumption: Assumption) {
  if (assumption.values === null) return null
  const values = Object.entries(assumption.values)
    .map(([key, value]) => `${key}=${assumptionValueText(value)}`)
    .join(' · ')
  return (
    <p className="muted">
      values used: <code>{values}</code>
    </p>
  )
}

function DemoDemandTab({ demo }: { demo: DemoProject }) {
  const demand: DemandSummary = demo.demand.demand

  return (
    <section className="card tab-panel" role="tabpanel" aria-label="Demand">
      <div className="page-heading">
        <h2>Demand</h2>
        <span className="badge">{formatLabel(demand.format)}</span>
      </div>

      <ReadOnlyNote>
        the stored demand below is what the demo run used. Uploading a new CSV is
        disabled; the numbers are rendered exactly as the API produced them.
      </ReadOnlyNote>

      <form className="demand-upload" onSubmit={(event) => event.preventDefault()}>
        <div className="field">
          <label htmlFor="demo-csv">Counts CSV (upload disabled in demo mode)</label>
          <input
            id="demo-csv"
            type="file"
            accept=".csv,text/csv"
            disabled
            title={READ_ONLY_TOOLTIP}
          />
        </div>
        <div className="submit-row">
          <DisabledAction>
            <button type="submit" disabled>
              Upload counts
            </button>
          </DisabledAction>
        </div>
      </form>

      <section className="demand-section" aria-label="Stored demand">
        <h3>Stored demand</h3>
        <p className="muted">
          {(demand.intersection_id ?? 'no intersection id') +
            ' · classes present: '}
          {demand.classes_present.length === 0
            ? '(none reported)'
            : demand.classes_present.join(', ')}
        </p>

        <table className="period-table">
          <thead>
            <tr>
              <th scope="col">Period</th>
              <th scope="col">Window</th>
              <th scope="col">Status</th>
              <th scope="col">Vehicles</th>
              <th scope="col">Covered</th>
            </tr>
          </thead>
          <tbody>
            {demand.periods.map((period) => {
              const chip = formatChip(period)
              return (
                <tr key={period.id}>
                  <td>
                    {period.label} <span className="muted">{period.id}</span>
                  </td>
                  <td>
                    <code>{period.window}</code>
                  </td>
                  <td>
                    <span className={chip.className}>{chip.text}</span>
                  </td>
                  <td>{period.total_vehicles}</td>
                  <td className="muted">{coveredLabel(period)}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </section>

      {demand.periods.some((period) => period.assumed_zero.length > 0) ? (
        <div className="note">
          <p>
            <strong>assumed</strong> — rows the upload left empty:
          </p>
          <ul>
            {demand.periods.flatMap((period) =>
              period.assumed_zero.map((row) => (
                <li key={`${period.id}:${row}`}>
                  <span className="assumed-tag">assumed</span>{' '}
                  <code>
                    {period.label}: {row}
                  </code>
                </li>
              )),
            )}
          </ul>
        </div>
      ) : null}

      <section className="demand-assumptions" aria-label="Assumptions applied">
        <h3>Assumptions applied</h3>
        {demand.assumptions.length === 0 ? (
          <p className="muted">
            None — full-format data carries its own approach, turn, class and
            counts.
          </p>
        ) : (
          <ul className="assumption-list">
            {demand.assumptions.map((assumption, index) => (
              <li key={`${index}:${assumption.kind}`} className="assumption-item">
                <p>
                  <span className="assumed-tag">assumed</span>{' '}
                  <strong>{assumption.kind}</strong> — {assumption.detail}
                </p>
                {assumptionValuesLine(assumption)}
              </li>
            ))}
          </ul>
        )}
      </section>

      {demand.notes.length > 0 ? (
        <div className="note" role="status">
          <p>
            <strong>Notes from the upload</strong>
          </p>
          <ul>
            {demand.notes.map((note, index) => (
              <li key={`${index}:${note}`}>{note}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  )
}

// --- Run & results tab -------------------------------------------------------

function DemoRunTab({ demo }: { demo: DemoProject }) {
  const latest = demo.results.latest
  const summaries = demo.results.results

  return (
    <section className="card tab-panel" role="tabpanel" aria-label="Run & results">
      <div className="page-heading">
        <h2>Run &amp; results</h2>
      </div>

      <ReadOnlyNote>
        the stored result below is a pre-computed snapshot. Starting a simulation
        or the optimizer is disabled while the backend is offline.
      </ReadOnlyNote>

      <div className="demo-actions">
        <DisabledAction>
          <button type="button" disabled>
            Run simulation
          </button>
        </DisabledAction>
        <DisabledAction>
          <button type="button" disabled>
            Run optimizer
          </button>
        </DisabledAction>
      </div>

      {summaries.length > 0 ? (
        <section className="demand-section" aria-label="Stored results">
          <h3>Stored results</h3>
          <ul>
            {summaries.map((summary) => (
              <li key={summary.id}>
                <code>{summary.id}</code> — {summary.kind}, periods{' '}
                {summary.periods.join(', ') || '(none)'} ·{' '}
                <span className="muted">{createdLabel(summary.created_at)}</span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {latest === null ? (
        <p className="note" role="status">
          The bundled demo carries no stored result payload (
          <code>results.latest</code> is null), so there is nothing to show.
          Nothing is fabricated here (AGENTS.md §2.4).
        </p>
      ) : (
        <ResultsView result={latest} />
      )}
    </section>
  )
}

// --- Plans tab ---------------------------------------------------------------

function DemoPlanCard({ plan }: { plan: PlanOutput }) {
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
          <p className="muted">No assumed demand values.</p>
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

function DemoPlansTab({ demo }: { demo: DemoProject }) {
  const cards = useMemo(() => planCards(demo.plans.plans), [demo.plans.plans])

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

      <ReadOnlyNote>
        the plans are the pre-computed recommendation bundled with the demo.
        Re-running the optimizer is disabled; the plan text is never reworded.
      </ReadOnlyNote>

      <div className="simulated-banner" role="note">
        <strong>{demo.plans.note}</strong>
      </div>

      {cards.length === 0 ? (
        <p className="note" role="status">
          The bundled demo carries no plans for this project.
        </p>
      ) : (
        cards.map((plan) => <DemoPlanCard key={plan.period_id} plan={plan} />)
      )}
    </section>
  )
}
