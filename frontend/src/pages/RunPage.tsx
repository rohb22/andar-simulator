/**
 * The Run & results tab (Task 4.6): analyze every period that has complete
 * counts in one job, optionally fix the cycle, watch the job's live `step`,
 * and read the results for all periods.
 *
 * Two rules from AGENTS.md drive this page:
 *
 * * §7 — a `no_data` period is shown but never sent: the optimizer does not
 *   invent demand, so the period list explains why it is not analyzed.
 * * §9/§10 — every number is a simulated estimate, and validation is shown with
 *   the level it was computed at. Those labels live in `ResultsView`.
 *
 * The optional cycle input is the ANDAR operator workflow: leave it blank and
 * Webster chooses; type a number (e.g. 180) and the backend keeps that cycle
 * and only splits it across phases by demand. The minimum-hold input is the
 * other half of that workflow: how long each direction is held (7–40 s,
 * default 10 s), so a low-demand plan grows its cycle instead of asking an
 * enforcer for an unusable 7 s hold. Both are sent for every analyzed period
 * via `optimizeRequest`, never clamped client-side — an out-of-bounds value
 * must come back from the API as a verbatim `400` (AGENTS.md §14: no silent
 * fallbacks).
 */

import { useEffect, useMemo, useState } from 'react'

import {
  ApiError,
  getDemand,
  getJob,
  getPhases,
  optimize,
} from '../api/client'
import type { BaselineMode, DemandSummary, Job } from '../api/types'
import ErrorNote from '../components/ErrorNote'
import ResultsView from '../components/ResultsView'
import {
  clearActiveJobId,
  isJobActive,
  pollJob,
  readActiveJobId,
  storeActiveJobId,
} from '../lib/jobPoll'
import {
  BASELINE_OPTIONS,
  CLEARANCE_PER_CHANGE_S,
  MAX_CYCLE_S,
  MIN_HOLD_RANGE_S,
  enteredCycleSeconds,
  optimizeRequest,
  parseBaselineInput,
  parseCycleInput,
  parseMinHoldInput,
  periodOptions,
} from '../lib/runView'

interface RunPageProps {
  projectId: string
}

export default function RunPage({ projectId }: RunPageProps) {
  const [demand, setDemand] = useState<DemandSummary | null>(null)
  const [demandLoaded, setDemandLoaded] = useState(false)
  const [demandError, setDemandError] = useState<unknown>(null)

  const [cycleText, setCycleText] = useState('')
  const [minHoldText, setMinHoldText] = useState(String(MIN_HOLD_RANGE_S.default))

  // "Current arrangement": what the recommended plan is compared with. The
  // default is the backend default (unregulated), so nothing is sent for it.
  const [baselineMode, setBaselineMode] = useState<BaselineMode>('unregulated')
  const [baselineGreens, setBaselineGreens] = useState<string[]>([])
  const [phaseNames, setPhaseNames] = useState<string[]>([])

  const [starting, setStarting] = useState(false)
  const [startError, setStartError] = useState<unknown>(null)
  const [job, setJob] = useState<Job | null>(null)
  const [pollError, setPollError] = useState<unknown>(null)

  // Load the stored demand summary; it owns the period list and its statuses.
  useEffect(() => {
    if (projectId === '') return
    let cancelled = false

    setDemand(null)
    setDemandLoaded(false)
    setDemandError(null)
    setCycleText('')
    setMinHoldText(String(MIN_HOLD_RANGE_S.default))
    setBaselineMode('unregulated')
    setBaselineGreens([])
    setPhaseNames([])
    setJob(null)
    setStartError(null)
    setPollError(null)

    getDemand(projectId)
      .then((body) => {
        if (cancelled) return
        setDemand(body.demand)
        setDemandLoaded(true)
      })
      .catch((cause: unknown) => {
        if (cancelled) return
        setDemandLoaded(true)
        setDemandError(cause)
      })

    // The derived phase plan names the green inputs of "Enter current timing…".
    // A failure leaves the list empty: that mode then says it has nothing to
    // enter timing for, instead of guessing phase names.
    getPhases(projectId)
      .then((body) => {
        if (cancelled) return
        const names = body.phases.map((phase) => phase.name)
        setPhaseNames(names)
        setBaselineGreens(Array(names.length).fill(''))
      })
      .catch(() => {
        if (!cancelled) setPhaseNames([])
      })

    return () => {
      cancelled = true
    }
  }, [projectId])

  // Returning to Step 3 while a job is still running must reconnect instead of
  // showing a fresh start button. The id is remembered per project; a done or
  // failed job is shown once and then forgotten.
  useEffect(() => {
    if (projectId === '') return
    const stored = readActiveJobId(projectId)
    if (stored === null) return

    let cancelled = false
    getJob(stored)
      .then((next) => {
        if (cancelled) return
        setJob(next)
        if (!isJobActive(next.status)) clearActiveJobId(projectId)
      })
      .catch((cause: unknown) => {
        if (cancelled) return
        if (cause instanceof ApiError && cause.code === 'NOT_FOUND') {
          clearActiveJobId(projectId)
          return
        }
        setPollError(cause)
      })

    return () => {
      cancelled = true
    }
  }, [projectId])

  // Remember the active job while it runs; forget it as soon as it settles.
  useEffect(() => {
    if (job === null) return
    if (isJobActive(job.status)) {
      storeActiveJobId(projectId, job.id)
    } else {
      clearActiveJobId(projectId)
    }
  }, [job, projectId])

  // Poll the job every 2 s until it is done or failed (the state machine is
  // `lib/jobPoll.ts`, unit-tested). Only the id and status are dependencies, so
  // a step/progress update does not restart the loop; a status change does,
  // which is what stops it at `done`/`failed`.
  const jobId = job?.id ?? null
  const jobStatus = job?.status ?? null

  useEffect(() => {
    if (jobId === null || !isJobActive(jobStatus)) return
    if (pollError !== null) return

    let cancelled = false

    pollJob(jobId, getJob, {
      cancelled: () => cancelled,
      onUpdate: (next) => {
        if (!cancelled) setJob(next)
      },
    }).catch((cause: unknown) => {
      if (!cancelled) setPollError(cause)
    })

    return () => {
      cancelled = true
    }
  }, [jobId, jobStatus, pollError])

  const options = useMemo(() => periodOptions(demand), [demand])
  const runnablePeriods = useMemo(
    () => options.filter((option) => option.selectable).map((option) => option.id),
    [options],
  )
  const cycle = parseCycleInput(cycleText)
  const minHold = parseMinHoldInput(minHoldText)
  const baselineInput = parseBaselineInput(
    { mode: baselineMode, greens: baselineGreens },
    phaseNames.length,
  )
  const enteredCycle = enteredCycleSeconds(baselineGreens)
  const running = job !== null && (job.status === 'queued' || job.status === 'running')
  const busy = starting || running

  const noDemand =
    demandError instanceof ApiError && demandError.code === 'NOT_FOUND'

  async function start() {
    if (runnablePeriods.length === 0 || busy) return
    if (
      cycle.error !== null ||
      minHold.error !== null ||
      baselineInput.error !== null
    ) {
      return
    }

    setStarting(true)
    setStartError(null)
    setPollError(null)
    setJob(null)

    try {
      const created = await optimize(
        projectId,
        optimizeRequest(runnablePeriods, cycle, minHold, baselineInput.request),
      )
      storeActiveJobId(projectId, created.id)
      setJob(created)
    } catch (cause) {
      setStartError(cause)
    } finally {
      setStarting(false)
    }
  }

  return (
    <section className="card tab-panel" role="tabpanel" aria-label="Run & results">
      <div className="page-heading">
        <div>
          <span className="eyebrow">Step 3 of 4</span>
          <h2>Run the traffic analysis</h2>
          <p className="section-intro">
            Every period with complete counts is analyzed together, so the plan
            covers the whole day.
          </p>
        </div>
        {job !== null ? <span className="status-badge">Analysis {job.status}</span> : null}
      </div>

      {!demandLoaded && demandError === null ? (
        <p className="muted">Loading the stored demand…</p>
      ) : null}

      {noDemand ? (
        <div className="note" role="status">
          <p>
            <strong>No demand is stored for this project.</strong> Upload counts
            in the <strong>Demand</strong> tab first — the optimizer will not
            invent demand.
          </p>
        </div>
      ) : null}

      {demandError !== null && !noDemand ? (
        <ErrorNote error={demandError} title="Could not load the stored demand" />
      ) : null}

      {demandError === null && demandLoaded && demand === null ? (
        <p className="muted">No demand summary was returned.</p>
      ) : null}

      {demand !== null ? (
        <>
          <section className="demand-section" aria-label="Periods">
            <h3>Periods in this analysis</h3>
            <p className="muted">
              {runnablePeriods.length} of {options.length} period
              {options.length === 1 ? '' : 's'} have complete counts and will be
              analyzed together.
            </p>
            {options.length === 0 ? (
              <p className="muted">The stored demand lists no periods.</p>
            ) : (
              <ul className="period-choice-list">
                {options.map((option) => (
                  <li key={option.id} className="period-choice">
                    <span className="period-choice-label">
                      <span>
                        <strong>{option.label}</strong>{' '}
                        <code>{option.window}</code>
                      </span>
                      <span className={option.chipClassName}>
                        {option.chipText}
                      </span>
                      <span className="muted">
                        {option.totalVehicles} vehicles
                      </span>
                    </span>
                    {option.selectable ? null : (
                      <p className="muted period-choice-reason">
                        Not analyzed: {option.reason}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="run-controls" aria-label="Run controls">
            <details className="inline-details">
              <summary>Advanced timing option</summary>

              <fieldset className="baseline-choice">
                <legend>Current arrangement</legend>
                <p className="muted">
                  This is what the new plan is compared with.
                </p>
                {BASELINE_OPTIONS.map((option) => (
                  <label key={option.value} className="baseline-option">
                    <input
                      type="radio"
                      name="run-baseline"
                      value={option.value}
                      checked={baselineMode === option.value}
                      disabled={busy}
                      onChange={() => {
                        setBaselineMode(option.value)
                        if (
                          option.value === 'entered' &&
                          baselineGreens.length !== phaseNames.length
                        ) {
                          setBaselineGreens(Array(phaseNames.length).fill(''))
                        }
                      }}
                    />
                    <span>{option.label}</span>
                  </label>
                ))}

                {baselineMode === 'entered' ? (
                  <div className="baseline-greens">
                    {phaseNames.length === 0 ? (
                      <p className="muted">
                        The phase plan has not loaded, so there is no phase to
                        enter timing for yet.
                      </p>
                    ) : (
                      <>
                        {phaseNames.map((name, index) => (
                          <div
                            className="editor-field cycle-field"
                            key={`${index}:${name}`}
                          >
                            <label htmlFor={`run-baseline-green-${index}`}>
                              {name} green (seconds)
                            </label>
                            <input
                              id={`run-baseline-green-${index}`}
                              type="number"
                              min={1}
                              max={120}
                              step={1}
                              inputMode="numeric"
                              placeholder="Current green"
                              value={baselineGreens[index] ?? ''}
                              disabled={busy}
                              onChange={(event) => {
                                const value = event.target.value
                                setBaselineGreens((current) => {
                                  const next = phaseNames.map(
                                    (_, position) => current[position] ?? '',
                                  )
                                  next[index] = value
                                  return next
                                })
                              }}
                            />
                          </div>
                        ))}
                        <p className="muted">
                          Cycle at these timings:{' '}
                          {enteredCycle === null
                            ? '—'
                            : `${enteredCycle} seconds`}{' '}
                          (greens + {CLEARANCE_PER_CHANGE_S} seconds clearance
                          per change).
                        </p>
                      </>
                    )}
                    {baselineInput.error !== null ? (
                      <p className="warning" role="alert">
                        {baselineInput.error}
                      </p>
                    ) : null}
                  </div>
                ) : null}
              </fieldset>

              <div className="editor-field cycle-field">
                <label htmlFor="run-min-hold">Minimum hold (seconds)</label>
                <input
                  id="run-min-hold"
                  type="number"
                  min={MIN_HOLD_RANGE_S.min}
                  max={MIN_HOLD_RANGE_S.max}
                  step={1}
                  inputMode="numeric"
                  value={minHoldText}
                  disabled={busy}
                  onChange={(event) => setMinHoldText(event.target.value)}
                  aria-describedby="run-min-hold-help"
                />
                <p className="muted" id="run-min-hold-help">
                  How long each direction is held. Raise it if local practice
                  needs longer holds.
                </p>
                {minHold.error !== null ? (
                  <p className="warning" role="alert">
                    {minHold.error}
                  </p>
                ) : null}
              </div>

              <div className="editor-field cycle-field">
                <label htmlFor="run-max-cycle">Maximum cycle (seconds)</label>
                <input
                  id="run-max-cycle"
                  type="number"
                  value={MAX_CYCLE_S}
                  readOnly
                  disabled
                  aria-describedby="run-max-cycle-help"
                />
                <p className="muted" id="run-max-cycle-help">
                  The longest rotation this tool allows.
                </p>
              </div>

              <div className="editor-field cycle-field">
                <label htmlFor="run-cycle">Fixed cycle (seconds)</label>
                <input
                  id="run-cycle"
                  type="number"
                  min={1}
                  step={1}
                  inputMode="numeric"
                  placeholder="Leave blank for automatic"
                  value={cycleText}
                  disabled={busy}
                  onChange={(event) => setCycleText(event.target.value)}
                />
                <p className="muted">
                  Optional. Leave blank to let ANDAR calculate a suitable cycle.
                  This only affects the recommended plan.
                </p>
                {cycle.error !== null ? (
                  <p className="warning" role="alert">
                    {cycle.error}
                  </p>
                ) : null}
              </div>
            </details>

            <div className="submit-row run-action-row">
              <button
                type="button"
                onClick={() => void start()}
                disabled={
                  runnablePeriods.length === 0 ||
                  busy ||
                  cycle.error !== null ||
                  minHold.error !== null ||
                  baselineInput.error !== null
                }
              >
                {starting ? (
                  <>
                    <span className="spinner" aria-hidden="true" />
                    Starting…
                  </>
                ) : (
                  'Find a better plan for every period'
                )}
              </button>
              <span className="muted">
                {runnablePeriods.length === 0
                  ? 'No period has complete counts yet — upload counts in Step 2'
                  : `Ready to analyze ${runnablePeriods.length} period${
                      runnablePeriods.length === 1 ? '' : 's'
                    }`}
              </span>
            </div>
          </section>

          <ErrorNote error={startError} title="Could not start the job" />
          <ErrorNote error={pollError} title="Lost contact with the job" />

          {running ? (
            <section className="run-progress" aria-live="polite">
              <p>
                <span className="spinner" aria-hidden="true" />
                <strong>{job.kind}</strong> job <code>{job.id}</code> —{' '}
                {job.progress}%
              </p>
              <progress
                className="progress-bar"
                max={100}
                value={job.progress}
                aria-label="Job progress"
              />
              <p className="muted run-step">
                {job.step ?? 'waiting for the first step…'}
              </p>
            </section>
          ) : null}

          {job !== null && job.status === 'failed' ? (
            <div className="error-note" role="alert">
              <p>
                <strong>
                  The {job.kind} job failed
                  {job.error !== null ? ` [${job.error.error.code}]` : ''}
                </strong>
              </p>
              {job.error !== null ? (
                <>
                  <p>{job.error.error.message}</p>
                  {job.error.error.details.length > 0 ? (
                    <ul>
                      {job.error.error.details.map((line, index) => (
                        <li key={`${index}:${line}`}>
                          <code>{line}</code>
                        </li>
                      ))}
                    </ul>
                  ) : null}
                </>
              ) : (
                <p>No error body was returned for this job.</p>
              )}
            </div>
          ) : null}

          {job !== null && job.status === 'done' && job.result !== null ? (
            <ResultsView result={job.result} />
          ) : null}
        </>
      ) : null}
    </section>
  )
}
