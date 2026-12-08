/**
 * Create one intersection project: draw a bbox on the map (backend fetches OSM
 * via Overpass) or upload an `.osm`/`.osm.xml` file. On 201 the app navigates
 * to `/p/:id?tab=network` and passes the create response (project + starting
 * junction choices) to the project page.
 *
 * Errors are rendered verbatim (`error.message` + each `details` line). The
 * client-side 0.5 km² guard is UX only — the backend re-checks it.
 */

import { useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'

import {
  createProject,
  createProjectFormData,
  createProjectMultipart,
} from '../api/client'
import type { BBox } from '../api/types'
import ErrorNote from '../components/ErrorNote'
import MapPicker from '../components/MapPicker'
import { isBboxWithinAreaLimit } from '../lib/geo'

type CreateMode = 'map' | 'file'

export default function ProjectCreate() {
  const navigate = useNavigate()

  const [mode, setMode] = useState<CreateMode>('map')
  const [name, setName] = useState('')
  const [bbox, setBbox] = useState<BBox | null>(null)
  const [osmFile, setOsmFile] = useState<File | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<unknown>(null)

  const bboxOk = bbox !== null && isBboxWithinAreaLimit(bbox)
  const selectionOk = mode === 'map' ? bboxOk : osmFile !== null
  const canSubmit = name.trim() !== '' && selectionOk && !submitting

  function changeMode(next: CreateMode) {
    if (next === mode) return
    setMode(next)
    // Start the new mode fresh: a file input cannot show a file retained in
    // state, and a preserved bbox must match the visibly drawn rectangle.
    setBbox(null)
    setOsmFile(null)
    setError(null)
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!canSubmit) return

    setSubmitting(true)
    setError(null)

    try {
      const result =
        mode === 'map' && bbox !== null
          ? await createProject({ name: name.trim(), bbox })
          : mode === 'file' && osmFile !== null
            ? await createProjectMultipart(
                createProjectFormData(name.trim(), osmFile),
              )
            : null

      // canSubmit guarantees one of the two inputs above; this is only a
      // defensive stop so a future edit cannot submit an empty form silently.
      if (result === null) {
        setSubmitting(false)
        return
      }

      navigate(`/p/${encodeURIComponent(result.project.id)}?tab=network`, {
        state: {
          project: result.project,
          junctionCandidates: result.junction_candidates,
        },
      })
    } catch (cause) {
      setError(cause)
      setSubmitting(false)
    }
  }

  return (
    <section className="create-page">
      <p className="back-link"><Link to="/">← Back to projects</Link></p>
      <span className="eyebrow">New intersection</span>
      <h1>Create a project</h1>
      <p className="page-intro">
        Name the intersection and select a small area around it. You’ll review
        the road layout before adding any traffic counts.
      </p>

      <form onSubmit={handleSubmit} className="create-form">
        <section className="form-section">
          <div className="section-number" aria-hidden="true">1</div>
          <div className="field">
            <label htmlFor="project-name">What should we call this intersection?</label>
            <input
              id="project-name"
              type="text"
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="e.g. National Avenue and Tupi Street"
              autoComplete="off"
            />
            <p className="field-help">Use a familiar local name. It will appear on the final plan.</p>
          </div>
        </section>

        <section className="form-section">
          <div className="section-number" aria-hidden="true">2</div>
          <div className="form-section-content">
            <fieldset className="field">
              <legend>How would you like to add the road layout?</legend>
              <div className="choice-grid">
                <label className={mode === 'map' ? 'choice-card selected' : 'choice-card'}>
                  <input
                    type="radio"
                    name="create-mode"
                    value="map"
                    checked={mode === 'map'}
                    onChange={() => changeMode('map')}
                  />
                  <span><strong>Select on a map</strong><small>Recommended for most users</small></span>
                </label>
                <label className={mode === 'file' ? 'choice-card selected' : 'choice-card'}>
                  <input
                    type="radio"
                    name="create-mode"
                    value="file"
                    checked={mode === 'file'}
                    onChange={() => changeMode('file')}
                  />
                  <span><strong>Upload an OSM file</strong><small>For users with an existing map file</small></span>
                </label>
              </div>
            </fieldset>

            {mode === 'map' ? (
              <div className="field">
                <div className="instruction-strip">
                  Click one corner of the intersection, then click the opposite corner.
                </div>
                <MapPicker onChange={setBbox} />
                {bbox === null ? (
                  <p className="field-help">
                    Keep the box close to one intersection for faster, clearer results.
                  </p>
                ) : null}
              </div>
            ) : (
              <div className="field">
                <label htmlFor="osm-file">Choose an OpenStreetMap file</label>
                <input
                  id="osm-file"
                  type="file"
                  accept=".osm,.osm.xml,.xml"
                  onChange={(event) => setOsmFile(event.target.files?.[0] ?? null)}
                />
                <p className="field-help">
                  {osmFile !== null ? `Selected: ${osmFile.name}` : 'Accepted formats: .osm, .osm.xml, or .xml'}
                </p>
              </div>
            )}
          </div>
        </section>

        <ErrorNote error={error} title="Could not create the project" />
        {error !== null ? (
          <p className="field-help">
            Need the map file? See{' '}
            <Link to="/help">Help → Getting the map data</Link>.
          </p>
        ) : null}

        <div className="submit-row form-submit">
          <button type="submit" disabled={!canSubmit} aria-busy={submitting}>
            {submitting ? (
              <><span className="spinner" aria-hidden="true" />Creating project…</>
            ) : (
              'Create and review intersection'
            )}
          </button>
          {mode === 'map' && bbox === null ? (
            <span className="muted">Select an area on the map to continue.</span>
          ) : null}
          {mode === 'map' && bbox !== null && !bboxOk ? (
            <span className="muted">Make the selected area 0.5 km² or smaller.</span>
          ) : null}
          {name.trim() === '' ? (
            <span className="muted">Add a project name to continue.</span>
          ) : null}
        </div>
      </form>
    </section>
  )
}
