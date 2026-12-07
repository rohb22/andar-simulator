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
              <th scope="col">NS green (s)</th>
              <th scope="col">EW green (s)</th>
              <th scope="col">Score mean</th>
              <th scope="col">Score std</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.rank}>
                <td>{row.rank}</td>
                <td>{row.cycleS}</td>
                <td>{row.nsGreenS}</td>
                <td>{row.ewGreenS}</td>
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

  return (
    <article className="card result-period" aria-label={period.period_label}>
      <div className="page-heading">
        <h3>
          {period.period_label} <code>{period.window}</code>
        </h3>
        <span className="badge">{period.kind}</span>
      </div>

      <p>
        <strong>{cycleLine(period.plan)}</strong>
      </p>
      <p className="muted">
        {period.plan.phases
          .map(
            (phase) =>
              `${phase.street} green ${phase.green_s} s (left turns ${phase.left_turns})`,
          )
          .join(' · ')}{' '}
        · min green {period.plan.min_green_s} s · max cycle{' '}
        {period.plan.max_cycle_s} s
      </p>

      <section className="result-section" aria-label="Before and after">
        <h4>Before vs. after</h4>
        <div className="chart-grid">
          {bars.map((bar) => (
            <MetricChart key={bar.key} bar={bar} />
          ))}
        </div>
        {anySpread ? null : (
          <p className="muted">
            No error bars: this result reports no <code>score_std</code> for the
            before/after summary.
          </p>
        )}
        <table className="period-table">
          <thead>
            <tr>
              <th scope="col">Metric</th>
              <th scope="col">Before</th>
              <th scope="col">After</th>
            </tr>
          </thead>
          <tbody>
            {bars.map((bar) => (
              <tr key={bar.key}>
                <td>
                  {bar.metric} ({bar.unit})
                </td>
                <td>{round2(bar.before)}</td>
                <td>{round2(bar.after)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="muted">
          Values are the API&rsquo;s simulated means; they are formatted, never
          recomputed here.
        </p>
      </section>

      <ApproachDelayTable period={period} />

      <ValidationBlock report={period.validation} />

      <AssumptionsList period={period} />

      <CandidateTable period={period} />
    </article>
  )
}

function OptimizeResults({ result }: { result: OptimizeResult }) {
  return (
    <section className="result-section" aria-label="Optimization result">
      <h3>Optimization result</h3>
      <p className="muted">
        {result.periods.length} period
        {result.periods.length === 1 ? '' : 's'} optimized ·{' '}
        {result.cache_hits} cached run{result.cache_hits === 1 ? '' : 's'} ·{' '}
        {result.wall_time_s} s wall time · objective{' '}
        <code>{result.objective}</code> · weights{' '}
        <code>{weightsLine(result.weights)}</code>
      </p>

      {result.skipped_periods.length > 0 ? (
        <section className="result-section" aria-label="Skipped periods">
          <h4>Skipped periods — never simulated with invented demand</h4>
          <ul className="skipped-list">
            {result.skipped_periods.map((skipped) => (
              <li key={skipped.id}>
                <code>{skipped.id}</code> — {skipped.message}
              </li>
            ))}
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
      <div className="simulated-banner" role="note">
        <strong>Simulated estimates — validate in the field.</strong>{' '}
        Every number below is SUMO microsimulation output for a typical day of
        the uploaded counts, not a field measurement.
      </div>

      {isOptimizeResult(result) ? (
        <OptimizeResults result={result} />
      ) : (
        <SimulateResults result={result} />
      )}
    </section>
  )
}
