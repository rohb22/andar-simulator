/**
 * The Demand tab (Task 4.5): download a template, upload a counts CSV, and
 * see which periods are ready.
 *
 * A rejected CSV is fixed in 30 seconds: every `CsvError` row is rendered
 * VERBATIM in a red table, the hint says nothing was overwritten, and — when
 * the rejection is about approach labels — the mapping form is opened with the
 * CSV labels already listed. The operator UI does not show a separate
 * assumptions block; inferred demand is handled server-side.
 */

import {
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
} from 'react'

import { ApiError, demandFormData, uploadDemand } from '../api/client'
import { CSV_TEMPLATES, downloadTemplate } from '../api/templates'
import type {
  CsvError,
  DemandSummary,
  DemandUploadOptions,
} from '../api/types'
import ErrorNote from '../components/ErrorNote'
import {
  APPROACH_TARGETS,
  coveredLabel,
  csvApproachLabels,
  formatChip,
  formatLabel,
  mentionsApproachLabels,
} from '../lib/demandView'

interface DemandPageProps {
  projectId: string
}

type CountsUnit = 'vehicles' | 'vph'

function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    return [error.message, ...error.details].join(' ')
  }
  return ''
}

export default function DemandPage({ projectId }: DemandPageProps) {
  // The file stays on this device until the upload; a mapping resubmit sends
  // exactly this same File.
  const [file, setFile] = useState<File | null>(null)
  const [labels, setLabels] = useState<string[]>([])
  const [mapping, setMapping] = useState<Record<string, string>>({})
  const [mappingOpen, setMappingOpen] = useState(false)

  const [busy, setBusy] = useState(false)
  const [summary, setSummary] = useState<DemandSummary | null>(null)
  const [csvErrors, setCsvErrors] = useState<CsvError[]>([])
  const [error, setError] = useState<unknown>(null)

  // The file's own unit. This is about the CSV, not an assumption panel.
  const [countsUnit, setCountsUnit] = useState<CountsUnit>('vehicles')

  // Only the latest pick may set the label list (text() is asynchronous).
  const pickToken = useRef(0)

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
    const options: DemandUploadOptions = { counts_unit: countsUnit }
    const approachMap = chosenMapping()
    if (Object.keys(approachMap).length > 0) {
      options.approach_map = approachMap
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

  function resubmitMapping(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (file === null || busy) return
    void submit(file, { ...currentOptions(), approach_map: chosenMapping() })
  }

  const chosenCount = Object.values(chosenMapping()).filter(
    (target) => target !== '',
  ).length

  return (
    <section className="card tab-panel" role="tabpanel" aria-label="Demand">
      <div className="page-heading">
        <div>
          <span className="eyebrow">Step 2 of 4</span>
          <h2>Add traffic counts</h2>
          <p className="section-intro">
            Upload one typical day of vehicle counts. We’ll check the file before replacing anything.
          </p>
        </div>
        {summary !== null ? (
          <span className="badge">{formatLabel(summary.format)}</span>
        ) : null}
      </div>
      <details className="template-panel demand-section">
        <summary>Need a spreadsheet template?</summary>
        <p className="muted">Choose the template that best matches the counts you have.</p>
        <ul className="template-links">
          {CSV_TEMPLATES.map((template) => (
            <li key={template.id}>
              <button
                type="button"
                className="button-link"
                onClick={() => downloadTemplate(template)}
              >
                {template.label}
              </button>
              <span className="muted">{template.hint}</span>
            </li>
          ))}
        </ul>
        <p className="muted">
          Templates are made in this browser, so they download even without an
          internet connection.
        </p>
      </details>

      <form className="demand-upload" onSubmit={upload}>
        <div className="field">
          <label htmlFor="demand-csv">Choose your traffic counts file</label>
          <input
            id="demand-csv"
            type="file"
            accept=".csv,text/csv"
            onChange={pickFile}
          />
          <p className="muted">
            CSV files only. Your existing counts stay unchanged if the new file
            has an error.
          </p>
        </div>
        <div className="field">
          <label htmlFor="counts-unit">The counts in this file are</label>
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
          <button type="submit" disabled={file === null || busy}>
            {busy ? (
              <>
                <span className="spinner" aria-hidden="true" />
                Uploading…
              </>
            ) : (
              'Check and upload counts'
            )}
          </button>
          {file !== null ? <span className="muted">{file.name}</span> : null}
        </div>
      </form>

      {csvErrors.length > 0 ? (
        <div className="error-note" role="alert">
          <p>
            <strong>
              We found problems in this file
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
            <h3>Counts ready for analysis</h3>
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
          </section>

        </>
      ) : null}
    </section>
  )
}
