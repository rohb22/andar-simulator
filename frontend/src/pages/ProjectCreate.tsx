/**
 * Create one intersection project: draw a bbox on the map (backend fetches OSM
 * via Overpass) or upload an `.osm`/`.osm.xml` file. On 201 the app navigates
 * to `/p/:id?tab=network` and shows the returned junction candidates there.
 *
 * Errors are rendered verbatim (`error.message` + each `details` line). The
 * client-side 0.5 km² guard is UX only — the backend re-checks it.
 */

import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'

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
    <section>
      <h1>New project</h1>
      <p className="muted">
        One project is one intersection (or a small cluster). The network is
        built from OpenStreetMap; you can review and correct it on the next
        page.
      </p>

      <form onSubmit={handleSubmit} className="create-form">
        <div className="field">
          <label htmlFor="project-name">Project name</label>
          <input
            id="project-name"
            type="text"
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="e.g. National Ave x Tupi St"
            autoComplete="off"
          />
          <p className="muted">Use the real intersection name — it goes on the plan.</p>
        </div>

        <fieldset className="field">
          <legend>Network source</legend>
          <label className="radio-row">
            <input
              type="radio"
              name="create-mode"
              value="map"
              checked={mode === 'map'}
              onChange={() => changeMode('map')}
            />
            Draw area on map
          </label>
          <label className="radio-row">
            <input
              type="radio"
              name="create-mode"
              value="file"
              checked={mode === 'file'}
              onChange={() => changeMode('file')}
            />
            Upload OSM file
          </label>
        </fieldset>

        {mode === 'map' ? (
          <div className="field">
            <MapPicker onChange={setBbox} />
            {bbox === null ? (
              <p className="muted">
                The area is fetched from OpenStreetMap with Overpass, so the
                backend needs internet access. Keep it tight around the junction.
              </p>
            ) : null}
          </div>
        ) : (
          <div className="field">
            <label htmlFor="osm-file">OSM file (.osm, .osm.xml)</label>
            <input
              id="osm-file"
              type="file"
              accept=".osm,.osm.xml,.xml"
              onChange={(event) => setOsmFile(event.target.files?.[0] ?? null)}
            />
            <p className="muted">
              {osmFile !== null
                ? `Selected: ${osmFile.name}`
                : 'An OSM XML export of the intersection area. Use this when Overpass is unavailable.'}
            </p>
          </div>
        )}

        <ErrorNote error={error} title="Could not create the project" />

        <div className="submit-row">
          <button type="submit" disabled={!canSubmit} aria-busy={submitting}>
            {submitting ? (
              <>
                <span className="spinner" aria-hidden="true" />
                Creating project…
              </>
            ) : (
              'Create project'
            )}
          </button>
          {mode === 'map' && bbox === null ? (
            <span className="muted">Draw a two-click area on the map first.</span>
          ) : null}
          {mode === 'map' && bbox !== null && !bboxOk ? (
            <span className="muted">
              Shrink the selection to 0.5 km² or less.
            </span>
          ) : null}
          {name.trim() === '' ? (
            <span className="muted">Enter a project name.</span>
          ) : null}
        </div>
      </form>
    </section>
  )
}
