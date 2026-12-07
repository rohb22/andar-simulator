/**
 * The Demand tab (Task 4.5): download a template, upload a counts CSV, and
 * read back exactly what the backend understood.
 *
 * Two rules drive this page (AGENTS.md §7, docs/api.md):
 *
 * 1. A rejected CSV is fixed in 30 seconds: every `CsvError` row is rendered
 *    VERBATIM in a red table, the hint says nothing was overwritten, and — when
 *    the rejection is about approach labels — the mapping form is opened with
 *    the CSV labels already listed.
 * 2. Nothing inferred is hidden: every `demand.assumptions` entry is shown
 *    prefixed "assumed" with the backend's own `detail`, `no_data` periods say
 *    in words that the optimizer will not invent demand, and the editable
 *    assumptions (turn split, counts unit, PH mix) resubmit the SAME file with
 *    the changed form fields.
 *
 * No number here is recomputed: the summary is rendered as the API sent it.
 * The only local arithmetic is the turn-split percent normalisation, which is
 * what the user is editing, and it is sent as fractions.
 */

import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
} from 'react'

import { ApiError, demandFormData, uploadDemand } from '../api/client'
import { CSV_TEMPLATES, templateObjectUrl } from '../api/templates'
import type {
  Assumption,
  AssumptionValue,
  CsvError,
  DemandSummary,
  DemandUploadOptions,
} from '../api/types'
import ErrorNote from '../components/ErrorNote'
import {
  APPROACH_TARGETS,
  assumptionValueText,
  splitFromValues,
  coveredLabel,
  csvApproachLabels,
  formatChip,
  formatLabel,
  mentionsApproachLabels,
  normalizeTurnSplit,
  notesLines,
  turnSplitWeights,
  TURN_KEYS,
  type TurnKey,
  type TurnSplit,
} from '../lib/demandView'

interface DemandPageProps {
  projectId: string
}

type CountsUnit = 'vehicles' | 'vph'

/** `values` of one assumption as one readable line — raw, never converted. */
function assumptionValues(values: Record<string, AssumptionValue>): string {
  return Object.entries(values)
    .map(([key, value]) => `${key}=${assumptionValueText(value)}`)
    .join(' · ')
}

function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    return [error.message, ...error.details].join(' ')
  }
  return ''
}

export default function DemandPage({ projectId }: DemandPageProps) {
  // The file stays on this device until the upload; every resubmit (mapping,
  // turn split, unit, PH mix) re-sends exactly this same File.
  const [file, setFile] = useState<File | null>(null)
  const [labels, setLabels] = useState<string[]>([])
  const [mapping, setMapping] = useState<Record<string, string>>({})
  const [mappingOpen, setMappingOpen] = useState(false)

  const [busy, setBusy] = useState(false)
  const [summary, setSummary] = useState<DemandSummary | null>(null)
  const [csvErrors, setCsvErrors] = useState<CsvError[]>([])
  const [error, setError] = useState<unknown>(null)

  // Editable-assumption state, seeded from the accepted summary.
  const [turnSplit, setTurnSplit] = useState<TurnSplit>({
    T: 70,
    R: 15,
    L: 15,
  })
  const [countsUnit, setCountsUnit] = useState<CountsUnit>('vehicles')
  const [assumePhMix, setAssumePhMix] = useState(false)

  // Only the latest pick may set the label list (text() is asynchronous).
  const pickToken = useRef(0)

  const templateUrls = useMemo(() => {
    const urls: Record<string, string> = {}
    for (const template of CSV_TEMPLATES) {
      urls[template.id] = templateObjectUrl(template.content)
    }
    return urls
  }, [])

  useEffect(() => {
    return () => {
      for (const url of Object.values(templateUrls)) URL.revokeObjectURL(url)
    }
  }, [templateUrls])

  // A new accepted summary re-seeds the controls with what the backend used.
  // Done here (not in an effect) so the values arrive with the same render.
  function seedControls(result: DemandSummary) {
    const split = result.assumptions.find(
      (assumption) => assumption.kind === 'turn_split',
    )
    const unit = result.assumptions.find(
      (assumption) => assumption.kind === 'counts_unit',
    )
    const mix = result.assumptions.find(
      (assumption) => assumption.kind === 'class_mix',
    )
    setTurnSplit(splitFromValues(split?.values ?? null))
    setCountsUnit(unit?.values?.unit === 'vph' ? 'vph' : 'vehicles')
    setAssumePhMix(mix !== undefined)
  }

  function pickFile(event: ChangeEvent<HTMLInputElement>) {
    const picked = event.target.files?.[0] ?? null
    setFile(picked)
    setCsvErrors([])
    setError(null)
    setMappingOpen(false)
    setLabels([])
    setMapping({})

    if (picked === null) return
    const token = pickToken.current + 1
    pickToken.current = token
    picked
      .text()
      .then((text) => {
        if (pickToken.current !== token) return
        const found = csvApproachLabels(text)
        setLabels(found)
        setMapping(
          Object.fromEntries(
            found.map((label) => [
              label,
              APPROACH_TARGETS.includes(label) ? label : '',
            ]),
          ),
        )
      })
      .catch(() => {
        // The file cannot be read in the browser; the backend will say why.
        if (pickToken.current === token) setLabels([])
      })
  }

  function chosenMapping(): Record<string, string> {
    const chosen: Record<string, string> = {}
    for (const [source, target] of Object.entries(mapping)) {
      if (source.trim() !== '' && target !== '') chosen[source] = target
    }
    return chosen
  }

  function currentOptions(): DemandUploadOptions {
    const options: DemandUploadOptions = {}
    const approachMap = chosenMapping()
    if (Object.keys(approachMap).length > 0) {
      options.approach_map = approachMap
    }
    if (summary !== null && summary.format !== 'full') {
      options.turn_split = turnSplitWeights(turnSplit)
      options.assume_ph_mix = assumePhMix
      options.counts_unit = countsUnit
    }
    return options
  }

  async function submit(sentFile: File, options: DemandUploadOptions) {
    if (busy) return
    setBusy(true)
    setCsvErrors([])
    setError(null)

    try {
      const result = await uploadDemand(
        projectId,
        demandFormData(sentFile, options),
      )
      setSummary(result)
      seedControls(result)
      setMappingOpen(false)
    } catch (cause) {
      if (cause instanceof ApiError && cause.csvErrors.length > 0) {
        setCsvErrors(cause.csvErrors)
      } else {
        setError(cause)
        if (mentionsApproachLabels(errorText(cause))) setMappingOpen(true)
      }
    } finally {
      setBusy(false)
    }
  }

  function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (file === null || busy) return
    void submit(file, currentOptions())
  }

  function resubmit() {
    if (file === null || busy) return
    void submit(file, currentOptions())
  }

  function resubmitMapping(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (file === null || busy) return
    void submit(file, { ...currentOptions(), approach_map: chosenMapping() })
  }

  function changeSplit(key: TurnKey, raw: string) {
    const number = raw.trim() === '' ? 0 : Number(raw)
    const next: TurnSplit = {
      ...turnSplit,
      [key]: Number.isFinite(number) ? number : 0,
    }
    setTurnSplit(normalizeTurnSplit(next.T, next.R, next.L, key))
  }

  const noteLines = summary === null ? [] : notesLines(summary.notes)
  const chosenCount = Object.values(chosenMapping()).filter(
    (target) => target !== '',
  ).length
  const splitSum = turnSplit.T + turnSplit.R + turnSplit.L
  const editable =
    summary !== null && summary.format !== 'full' ? summary : null

  return (
    <section className="card tab-panel" role="tabpanel" aria-label="Demand">
      <div className="page-heading">
        <h2>Demand</h2>
        {summary !== null ? (
          <span className="badge">{formatLabel(summary.format)}</span>
        ) : null}
      </div>
      <p className="muted">
        One typical day of counts, split into the four time-of-day periods. The
        backend decides the CSV schema from its header; anything it has to infer
        is listed below as <strong>assumed</strong> — never silently.
      </p>

      <section className="demand-section" aria-label="CSV templates">
        <h3>Start from a template</h3>
        <ul className="template-links">
          {CSV_TEMPLATES.map((template) => (
            <li key={template.id}>
              <a
                className="button-link"
                href={templateUrls[template.id]}
                download={template.filename}
              >
                {template.label}
              </a>
              <span className="muted">{template.hint}</span>
            </li>
          ))}
        </ul>
      </section>

      <form className="demand-upload" onSubmit={upload}>
        <div className="field">
          <label htmlFor="demand-csv">Counts CSV</label>
          <input
            id="demand-csv"
            type="file"
            accept=".csv,text/csv"
            onChange={pickFile}
          />
          <p className="muted">
            The file is only read when you upload it. Times are a typical day
            (there is no date column).
          </p>
        </div>
        <div className="submit-row">
          <button type="submit" disabled={file === null || busy}>
            {busy ? (
              <>
                <span className="spinner" aria-hidden="true" />
                Uploading…
              </>
            ) : (
              'Upload counts'
            )}
          </button>
          {file !== null ? <span className="muted">{file.name}</span> : null}
        </div>
      </form>

      {csvErrors.length > 0 ? (
        <div className="error-note" role="alert">
          <p>
            <strong>
              The backend rejected this CSV — every row error, verbatim
            </strong>
          </p>
          <table className="error-table">
            <thead>
              <tr>
                <th scope="col">Row</th>
                <th scope="col">Code</th>
                <th scope="col">Message</th>
              </tr>
            </thead>
            <tbody>
              {csvErrors.map((row, index) => (
                <tr key={`${index}:${row.row}:${row.code}`}>
                  <td>{row.row}</td>
                  <td>
                    <code>{row.code}</code>
                  </td>
                  <td>{row.message}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p>
            <strong>Fix the CSV and re-upload; nothing was overwritten.</strong>
            {summary !== null
              ? ' The demand shown below is still the stored one.'
              : ''}
          </p>
        </div>
      ) : null}

      <ErrorNote error={error} title="Could not upload the counts" />

      {labels.length > 0 ? (
        <section className="demand-section" aria-label="Approach mapping">
          <div className="page-heading">
            <h3>Approach labels in this CSV</h3>
            {!mappingOpen ? (
              <button
                type="button"
                className="link-button"
                onClick={() => setMappingOpen(true)}
              >
                Review mapping
              </button>
            ) : null}
          </div>
          <p className="muted">
            Every CSV label must map to one of the network&rsquo;s approach
            labels (N/E/S/W). The upload error above lists the labels valid at
            this junction verbatim.
          </p>
          {mappingOpen ? (
            <form onSubmit={resubmitMapping}>
              <div className="mapping-rows">
                {labels.map((label) => (
                  <div key={label} className="editor-field">
                    <label htmlFor={`map-${label}`}>
                      CSV label <code>{label}</code>
                    </label>
                    <select
                      id={`map-${label}`}
                      value={mapping[label] ?? ''}
                      onChange={(event) =>
                        setMapping((current) => ({
                          ...current,
                          [label]: event.target.value,
                        }))
                      }
                    >
                      <option value="">— choose N/E/S/W —</option>
                      {APPROACH_TARGETS.map((target) => (
                        <option key={target} value={target}>
                          {target}
                        </option>
                      ))}
                    </select>
                  </div>
                ))}
              </div>
              <div className="submit-row">
                <button
                  type="submit"
                  disabled={busy || file === null || chosenCount === 0}
                >
                  {busy ? 'Re-uploading…' : 'Re-upload with this mapping'}
                </button>
                <button
                  type="button"
                  className="link-button"
                  onClick={() => setMappingOpen(false)}
                >
                  Cancel
                </button>
                <span className="muted">
                  {chosenCount} of {labels.length} label
                  {labels.length === 1 ? '' : 's'} mapped
                </span>
              </div>
            </form>
          ) : null}
        </section>
      ) : null}

      {summary !== null ? (
        <>
          <section className="demand-section" aria-label="Stored demand">
            <h3>Stored demand</h3>
            <p className="muted">
              {(summary.intersection_id ?? 'no intersection id') +
                ' · classes present: '}
              {summary.classes_present.length === 0
                ? '(none reported)'
                : summary.classes_present.join(', ')}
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
                {summary.periods.map((period) => {
                  const chip = formatChip(period)
                  return (
                    <tr key={period.id}>
                      <td>
                        {period.label}{' '}
                        <span className="muted">{period.id}</span>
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
            <p className="muted">
              Status and covered minutes are the API&rsquo;s own numbers, not
              recomputed here.
            </p>
          </section>

          {summary.periods.some(
            (period) => period.assumed_zero.length > 0,
          ) ? (
            <div className="note">
              <p>
                <strong>assumed</strong> — rows the upload left empty:
              </p>
              <ul>
                {summary.periods.flatMap((period) =>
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

          {noteLines.length > 0 ? (
            <div className="note" role="status">
              <p>
                <strong>Notes from the upload</strong>
              </p>
              <ul>
                {noteLines.map((line, index) => (
                  <li key={`${index}:${line}`}>{line}</li>
                ))}
              </ul>
            </div>
          ) : null}

          <section
            className="demand-assumptions"
            aria-label="Assumptions applied"
          >
            <h3>Assumptions applied</h3>
            {summary.assumptions.length === 0 ? (
              <p className="muted">
                None — full-format data carries its own approach, turn, class
                and counts.
              </p>
            ) : (
              <>
                <p className="muted">
                  Every inferred dimension, exactly as the backend reported it.
                </p>
                <ul className="assumption-list">
                  {summary.assumptions.map((assumption, index) => (
                    <li
                      key={`${index}:${assumption.kind}`}
                      className="assumption-item"
                    >
                      <p>
                        <span className="assumed-tag">assumed</span>{' '}
                        <strong>{assumption.kind}</strong> —{' '}
                        {assumption.detail}
                      </p>
                      {assumptionValuesLine(assumption)}
                      <p className="muted">
                        {assumption.editable
                          ? 'editable below — changing it re-uploads this same file'
                          : 'not editable: no uploaded data could correct it'}
                      </p>
                    </li>
                  ))}
                </ul>
              </>
            )}

            {editable !== null ? (
              <div className="demand-controls">
                <h4>Change an assumption and re-upload the same file</h4>
                <p className="muted">
                  The stored demand is replaced only when the new upload is
                  accepted; a rejection leaves it as it is.
                </p>

                <div className="editor-field">
                  <span>Turn split (percent)</span>
                  <div className="turn-split-row">
                    {TURN_KEYS.map((key) => (
                      <label key={key} htmlFor={`split-${key}`}>
                        {key}
                        <input
                          id={`split-${key}`}
                          type="number"
                          min={0}
                          max={100}
                          step={1}
                          value={turnSplit[key]}
                          onChange={(event) =>
                            changeSplit(key, event.target.value)
                          }
                        />
                        %
                      </label>
                    ))}
                  </div>
                  <p className="muted">
                    computed split: T {turnSplit.T}% · R {turnSplit.R}% · L{' '}
                    {turnSplit.L}% (sum {splitSum}%) — the edited turn keeps its
                    value, the other two rebalance.
                  </p>
                  <p className="muted">
                    sent as <code>{JSON.stringify(turnSplitWeights(turnSplit))}</code>
                  </p>
                </div>

                <label className="checkbox-row" htmlFor="assume-ph-mix">
                  <input
                    id="assume-ph-mix"
                    type="checkbox"
                    checked={assumePhMix}
                    onChange={(event) => setAssumePhMix(event.target.checked)}
                  />
                  <span>
                    Split the counts into an assumed PH vehicle mix —{' '}
                    <strong>GUESS — pending citation</strong>. Off simulates
                    every counted vehicle as a <code>car</code>.
                  </span>
                </label>

                <div className="editor-field">
                  <label htmlFor="counts-unit">Counts unit</label>
                  <select
                    id="counts-unit"
                    value={countsUnit}
                    onChange={(event) =>
                      setCountsUnit(event.target.value as CountsUnit)
                    }
                  >
                    <option value="vehicles">vehicles per time bin</option>
                    <option value="vph">vehicles per hour (converted)</option>
                  </select>
                </div>

                <div className="submit-row">
                  <button
                    type="button"
                    onClick={resubmit}
                    disabled={busy || file === null}
                  >
                    {busy ? (
                      <>
                        <span className="spinner" aria-hidden="true" />
                        Re-uploading…
                      </>
                    ) : (
                      'Re-upload with these assumptions'
                    )}
                  </button>
                  <span className="muted">
                    {file === null
                      ? 'pick the CSV again to re-upload'
                      : `same file: ${file.name}`}
                  </span>
                </div>
              </div>
            ) : (
              <p className="muted">
                Full-format data has no editable assumptions.
              </p>
            )}
          </section>
        </>
      ) : null}
    </section>
  )
}

/** The `values` line of one assumption, or nothing when it carries none. */
function assumptionValuesLine(assumption: Assumption) {
  if (assumption.values === null) return null
  return (
    <p className="muted">
      values used: <code>{assumptionValues(assumption.values)}</code>
    </p>
  )
}
