/**
 * The result panels of the Run & results tab (Task 4.6).
 *
 * Every screen starts with the persistent banner **"Simulated estimates —
 * validate in the field"** (AGENTS.md §9/§10): a number here is SUMO output,
 * never a field measurement. Nothing is recomputed; the API's values are
 * formatted, and a field the stored payload does not carry is omitted with a
 * plain-language note instead of being shown as zero (phase 3 audit DRIFT-2:
 * `PlanOutput.before/after` are an 8-field summary).
 *
 * The GEH badge always carries the level it was computed at, and a `no_data`
 * report is grey, never green.
 */

import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ErrorBar,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'

import { isOptimizeResult } from '../api/client'
import type {
  GehReport,
  Metrics,
  OptimizeResult,
  PlanOutput,
  SimulateResult,
} from '../api/types'
import { assumptionValueText } from '../lib/demandView'
import {
  comparedWithText,
  planWhyText,
  timingBadge,
  verdictBanner,
} from '../lib/plansView'
import {
  barData,
  candidateRows,
  cycleLine,
  gehBadge,
  metricsRows,
  type CandidateEntry,
  type MetricBar,
} from '../lib/runView'

const BEFORE_COLOR = '#9ca3af'
const AFTER_COLOR = '#2563eb'

// --- Small shared pieces -----------------------------------------------------

function weightsLine(weights: Record<string, number>): string {
  return Object.entries(weights)
    .map(([key, value]) => `${key}=${value}`)
    .join(', ')
}

function round2(value: number): string {
  return Number.isInteger(value) ? String(value) : String(Math.round(value * 100) / 100)
}

function MetricsTable({ metrics }: { metrics: Partial<Metrics> }) {
  const rows = metricsRows(metrics)
  return (
    <table className="period-table metrics-table">
      <thead>
        <tr>
          <th scope="col">Metric</th>
          <th scope="col">Value</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.label}>
            <td>{row.label}</td>
            <td>{row.value}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

/** The GEH badge (with its level) plus the pair table the API sent. */
function ValidationBlock({ report }: { report: GehReport }) {
  const badge = gehBadge(report)
  const showTurn = report.level === 'turn'

  return (
    <section className="result-section" aria-label="Validation (GEH)">
      <h4>Validation — simulated vs. uploaded counts</h4>
      <p>
        <span className={badge.className}>{badge.label}</span>{' '}
        <span className="muted">{badge.detail}</span>
      </p>
      {report.pairs.length === 0 ? (
        <p className="muted">No observed pair to compare.</p>
      ) : (
        <table className="period-table geh-table">
          <thead>
            <tr>
              <th scope="col">Approach</th>
              {showTurn ? <th scope="col">Turn</th> : null}
              <th scope="col">Observed</th>
              <th scope="col">Simulated</th>
              <th scope="col">GEH</th>
            </tr>
          </thead>
          <tbody>
            {report.pairs.map((pair, index) => (
              <tr key={`${index}:${pair.approach}:${pair.turn}`}>
                <td>{pair.approach === '' ? '— (whole intersection)' : pair.approach}</td>
                {showTurn ? <td>{pair.turn === '' ? '—' : pair.turn}</td> : null}
                <td>{round2(pair.observed)}</td>
                <td>{round2(pair.simulated)}</td>
                <td>{round2(pair.geh)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p className="muted">
        GEH below 5 for most pairs is the usual target (AGENTS.md §10). These
        are simulated counts, not a field survey.
      </p>
    </section>
  )
}

// --- Simulate result ---------------------------------------------------------

function SimulateResults({ result }: { result: SimulateResult }) {
  return (
    <section className="result-section" aria-label="Simulation result">
      <h3>
        Before-scenario simulation — <code>{result.period_id}</code>
      </h3>
      <p className="muted">
        Scenario <code>{result.scenario}</code>: the current network with its
        existing or absent control, as the backend ran it.
      </p>

      <h4>Metrics</h4>
      <MetricsTable metrics={result.metrics} />

      <ValidationBlock report={result.validation} />
    </section>
  )
}

// --- Optimize result ---------------------------------------------------------

/** One grouped before/after bar pair with the seed spread when reported. */
function MetricChart({ bar }: { bar: MetricBar }) {
  const hasSpread = bar.before_range !== null || bar.after_range !== null
  const rows = [
    {
      name: 'before',
      value: bar.before,
      range: bar.before_range ?? [bar.before, bar.before],
    },
    {
      name: 'after',
      value: bar.after,
      range: bar.after_range ?? [bar.after, bar.after],
    },
  ]

  return (
    <figure className="chart-block">
      <figcaption>
        {bar.metric} ({bar.unit})
      </figcaption>
      <ResponsiveContainer width="100%" height={220}>
        <BarChart data={rows} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
          <CartesianGrid strokeDasharray="3 3" />
          <XAxis dataKey="name" />
          <YAxis width={72} />
          <Tooltip />
          <Bar dataKey="value" name={bar.metric}>
            <Cell fill={BEFORE_COLOR} />
            <Cell fill={AFTER_COLOR} />
            {hasSpread ? (
              <ErrorBar dataKey="range" width={4} strokeWidth={1} />
            ) : null}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
      <p className="muted chart-legend">
        grey = before · blue = after
        {hasSpread ? ' · whiskers = ± score_std (seed variance)' : ''}
      </p>
    </figure>
  )
}

function ApproachDelayTable({ period }: { period: PlanOutput }) {
  // DRIFT-2: the stored copies may carry only 8 of the 15 Metrics fields.
  const after = (period.after as Partial<Metrics>).avg_delay_per_approach
  const before = (period.before as Partial<Metrics>).avg_delay_per_approach

  if (after === undefined || Object.keys(after).length === 0) {
    return (
      <section className="result-section" aria-label="Per-approach delay">
        <h4>Per-approach delay</h4>
        <p className="muted">
          This stored result did not report per-approach delay. The
          <code> before</code>/<code>after</code> copies in a plan carry 8 of
          the 15 metric fields (phase 3 contract audit DRIFT-2), so the table is
          omitted rather than filled with zeros.
        </p>
      </section>
    )
  }

  return (
    <section className="result-section" aria-label="Per-approach delay">
      <h4>Per-approach delay (s)</h4>
      <table className="period-table">
        <thead>
          <tr>
            <th scope="col">Approach</th>
            <th scope="col">Before</th>
            <th scope="col">After</th>
          </tr>
        </thead>
        <tbody>
          {Object.entries(after).map(([approach, value]) => {
            const beforeValue = before?.[approach]
            return (
              <tr key={approach}>
                <td>{approach}</td>
                <td>{beforeValue === undefined ? '—' : round2(beforeValue)}</td>
                <td>{round2(value)}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </section>
  )
}

function AssumptionsList({ period }: { period: PlanOutput }) {
  return (
    <section className="result-section" aria-label="Demand basis">
      <h4>Demand basis</h4>
      <p>
        <strong>{period.demand_basis}</strong>
      </p>
      {period.assumptions.length === 0 ? (
        <p className="muted">
          No assumptions — the uploaded data carried its own approach, turn and
          class split.
        </p>
      ) : (
        <ul className="assumption-list">
          {period.assumptions.map((assumption, index) => (
            <li key={`${index}:${assumption.kind}`} className="assumption-item">
              <p>
                <span className="assumed-tag">assumed</span>{' '}
                <strong>{assumption.kind}</strong> — {assumption.detail}
              </p>
              {assumption.values === null ? null : (
                <p className="muted">
                  values used:{' '}
                  <code>
                    {Object.entries(assumption.values)
                      .map(([key, value]) => `${key}=${assumptionValueText(value)}`)
                      .join(' · ')}
                  </code>
                </p>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function CandidateTable({ period }: { period: PlanOutput }) {
  // Additive raw payload: only present when the stored result kept it. Absent
  // -> say so; never fabricate a candidate list.
  const extra = period as PlanOutput & { candidates_top10?: CandidateEntry[] }
  const rows = candidateRows(extra.candidates_top10)

  return (
    <section className="result-section" aria-label="Candidates">
      <h4>Candidate plans (top 10)</h4>
      {rows.length === 0 ? (
        <p className="muted">
          This stored result carries no <code>candidates_top10</code> table, so
          none is shown.
        </p>
      ) : (
        <table className="period-table">
          <thead>
            <tr>
              <th scope="col">#</th>
              <th scope="col">Cycle (s)</th>
              <th scope="col">Phases (green s)</th>
              <th scope="col">Score mean</th>
              <th scope="col">Score std</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.rank}>
                <td>{row.rank}</td>
                <td>{row.cycleS}</td>
                <td>{row.phaseGreens}</td>
                <td>{row.scoreMean}</td>
                <td>{row.scoreStd}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}

function PeriodResult({ period }: { period: PlanOutput }) {
  const bars = barData(period.before, period.after)
  const anySpread = bars.some(
    (bar) => bar.before_range !== null || bar.after_range !== null,
  )
  const improved = period.after.score < period.before.score
  const badge = timingBadge(period.constraints)
  const why = planWhyText(period.text)
  const verdict = verdictBanner(period.recommendation)
  const compared = comparedWithText(period.baseline)

  return (
    <article className="card result-period" aria-label={period.period_label}>
      <div className="page-heading">
        <div>
          <span className="plan-time">{period.window}</span>
          <h3>{period.period_label}</h3>
        </div>
        <span className={improved ? 'decision-pill ready' : 'decision-pill hold'}>
          {improved ? 'Improved' : 'Current setup is better'}
        </span>
      </div>

      {compared === null ? null : (
        <p className="compared-with">{compared}</p>
      )}

      {verdict === null ? null : (
        <div className={verdict.className} role="status">
          <strong>{verdict.label}</strong>
          <p>{verdict.text}</p>
        </div>
      )}

      <div className="result-summary-grid">
        <div>
          <span>Average delay</span>
          <strong>{round2(period.before.avg_delay_s)} → {round2(period.after.avg_delay_s)} sec</strong>
        </div>
        <div>
          <span>Average queue</span>
          <strong>{round2(period.before.avg_queue_veh)} → {round2(period.after.avg_queue_veh)} vehicles</strong>
        </div>
        <div>
          <span>Vehicles per hour</span>
          <strong>{round2(period.before.throughput_vph)} → {round2(period.after.throughput_vph)}</strong>
        </div>
      </div>

      <details className="result-details">
        <summary>View charts and technical details</summary>
        <p className="cycle-summary">
          <strong>{cycleLine(period.plan)}</strong>
          {badge === null ? null : (
            <span className={badge.className}>{badge.text}</span>
          )}
        </p>
        {why === null ? null : <p className="plan-why">{why}</p>}
        <section className="result-section" aria-label="Before and after">
          <div className="chart-grid">
            {bars.map((bar) => <MetricChart key={bar.key} bar={bar} />)}
          </div>
          {anySpread ? null : <p className="muted">Seed variance was not reported for this result.</p>}
        </section>
        <ApproachDelayTable period={period} />
        <ValidationBlock report={period.validation} />
        <AssumptionsList period={period} />
        <CandidateTable period={period} />
      </details>
    </article>
  )
}

function OptimizeResults({ result }: { result: OptimizeResult }) {
  return (
    <section className="result-section" aria-label="Optimization result">
      <h3>Results by time period</h3>
      <details className="result-run-details">
        <summary>Analysis details</summary>
        <p>
          {result.periods.length} periods analyzed · {result.cache_hits} cached
          runs · {result.wall_time_s} seconds · objective {result.objective} ·
          weights {weightsLine(result.weights)}
        </p>
      </details>

      {result.skipped_periods.length > 0 ? (
        <section className="result-section" aria-label="Skipped periods">
          <h4>Skipped periods — never simulated with invented demand</h4>
          <ul className="skipped-list">
            {result.skipped_periods.map((skipped) => {
              // An over-capacity period carries the same verdict the optimizer
              // wrote, so it reads as an explanation rather than a bare skip.
              const verdict = verdictBanner(skipped.recommendation)
              return (
                <li key={skipped.id}>
                  <code>{skipped.id}</code>
                  {verdict === null ? (
                    <span> — {skipped.message}</span>
                  ) : (
                    <div className={verdict.className} role="status">
                      <strong>{verdict.label}</strong>
                      <p>{verdict.text}</p>
                    </div>
                  )}
                </li>
              )
            })}
          </ul>
        </section>
      ) : null}

      {result.periods.map((period) => (
        <PeriodResult key={period.period_id} period={period} />
      ))}
    </section>
  )
}

// --- Entry point -------------------------------------------------------------

export default function ResultsView({
  result,
}: {
  result: SimulateResult | OptimizeResult
}) {
  return (
    <section className="results" aria-label="Results">
      <p className="simulation-note">
        Simulated estimates based on one typical day. Validate changes on site.
      </p>

      {isOptimizeResult(result) ? (
        <OptimizeResults result={result} />
      ) : (
        <SimulateResults result={result} />
      )}
    </section>
  )
}
