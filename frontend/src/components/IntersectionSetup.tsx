/**
 * Intersection curation canvas (Task C.4): the centre junction dots and one
 * row per named street arm.
 *
 * Clicking dots on the map toggles the centre (multi-select, for long/merged
 * intersections); this panel owns the curation document and posts it back as a
 * FULL replacement. Phases are derived downstream, so the read-only preview
 * asks `GET /phases` after a save rather than letting the user edit a plan that
 * no longer matches the arms.
 *
 * Warnings, the demand-cleared note and every error render VERBATIM
 * (AGENTS.md §7/§14). Styling follows docs/ui-design.md: plain CSS classes,
 * cards, no client-side rewording.
 */

import { useEffect, useMemo, useState } from 'react'

import {
  getIntersection,
  getPhases,
  saveIntersection,
} from '../api/client'
import type {
  IntersectionDoc,
  IntersectionResponse,
  NetworkGeometry,
} from '../api/types'
import {
  ARM_MODE_ARROWS,
  ARM_MODE_LABELS,
  buildArmGroups,
  largestJunction,
  savePayload,
  setArmMode,
  setArmName,
  type ArmGroup,
  type ArmMode,
} from '../lib/intersectionView'
import ErrorNote from './ErrorNote'

interface IntersectionSetupProps {
  projectId: string
  network: NetworkGeometry
  /** The selected centre dots; `null` until the curation is loaded. */
  centerJunctionIds: string[] | null
  onCenterChange: (junctionIds: string[]) => void
  /**
   * The full saved document, so the map can draw only the kept arms. Fires on
   * load and after every save, with the same document this panel is editing.
   */
  onCurationChange?: (document: IntersectionDoc) => void
  /** After a save: refetch the network geometry (status/labels may change). */
  onSaved?: () => void
}

/** The arm's rendered detail: edge ids, compass labels and lane counts. */
function armDetail(
  group: ArmGroup,
  network: NetworkGeometry,
): string {
  return group.ids
    .map((edgeId) => {
      const edge = network.edges.find((candidate) => candidate.id === edgeId)
      const label = edge?.label ? ` (${edge.label})` : ''
      const lanes = edge?.lane_count
      return `${edgeId}${label}${lanes === undefined ? '' : `, ${lanes} lane${lanes === 1 ? '' : 's'}`}`
    })
    .join(' · ')
}

export default function IntersectionSetup({
  projectId,
  network,
  centerJunctionIds,
  onCenterChange,
  onCurationChange,
  onSaved,
}: IntersectionSetupProps) {
  const [document, setDocument] = useState<IntersectionDoc | null>(null)
  const [response, setResponse] = useState<IntersectionResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<unknown>(null)

  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<unknown>(null)
  const [note, setNote] = useState<string | null>(null)

  const [phaseNames, setPhaseNames] = useState<string[] | null>(null)
  const [previewError, setPreviewError] = useState<unknown>(null)

  useEffect(() => {
    if (projectId === '') return
    let cancelled = false

    setLoading(true)
    setLoadError(null)
    setPhaseNames(null)
    setPreviewError(null)

    getIntersection(projectId)
      .then((body) => {
        if (cancelled) return
        setResponse(body)
        setDocument(body.intersection)
        onCenterChange(body.intersection.center_junctions)
        onCurationChange?.(body.intersection)
        return getPhases(projectId)
          .then((phases) => {
            if (!cancelled) {
              setPhaseNames(phases.phases.map((phase) => phase.name))
            }
          })
          .catch((cause: unknown) => {
            if (!cancelled) setPreviewError(cause)
          })
      })
      .catch((cause: unknown) => {
        if (!cancelled) setLoadError(cause)
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => {
      cancelled = true
    }
    // `onCenterChange` is a parent setter; the project id is what reloads.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId])

  const { groups, internal } = useMemo(() => {
    if (document === null || centerJunctionIds === null) {
      return { groups: [] as ArmGroup[], internal: [] as string[] }
    }
    return buildArmGroups(network.edges, document, centerJunctionIds)
  }, [document, network.edges, centerJunctionIds])

  const centre = centerJunctionIds ?? []
  const warnings = response?.warnings ?? []

  function clearFeedback() {
    setSaveError(null)
    setNote(null)
  }

  function chooseMode(group: ArmGroup, mode: ArmMode) {
    setDocument((current) =>
      current === null ? current : setArmMode(current, group, mode),
    )
    clearFeedback()
  }

  function rename(group: ArmGroup, name: string) {
    setDocument((current) =>
      current === null ? current : setArmName(current, group, name),
    )
    clearFeedback()
  }

  function useLargest() {
    const largest = largestJunction(network.edges)
    if (largest !== null) {
      onCenterChange([largest])
      clearFeedback()
    }
  }

  async function save() {
    if (document === null || saving || centre.length === 0) return

    setSaving(true)
    setSaveError(null)
    setNote(null)
    try {
      const payload = savePayload(centre, groups)
      const result = await saveIntersection(projectId, payload)
      setResponse(result)
      setDocument(result.intersection)
      onCenterChange(result.intersection.center_junctions)
      onCurationChange?.(result.intersection)
      setNote(result.note ?? null)
      onSaved?.()

      try {
        const phases = await getPhases(projectId)
        setPhaseNames(phases.phases.map((phase) => phase.name))
        setPreviewError(null)
      } catch (cause) {
        setPreviewError(cause)
      }
    } catch (cause) {
      setSaveError(cause)
    } finally {
      setSaving(false)
    }
  }

  return (
    <section className="card intersection-setup" aria-label="Intersection setup">
      <div className="page-heading">
        <div>
          <h3>Choose the intersection and name its streets</h3>
          <p className="muted">
            Click the junction dot(s) that make up this intersection. Long or
            merged intersections = select several dots.
          </p>
        </div>
        <span className="status">
          {centre.length} dot{centre.length === 1 ? '' : 's'} selected
        </span>
      </div>

      {loading ? <p className="muted">Loading the intersection…</p> : null}

      <ErrorNote error={loadError} title="Could not load the intersection" />

      {!loading && loadError === null ? (
        <>
          {centre.length === 0 ? (
            <div className="warning-note" role="status">
              <p>No junction dot is selected as the intersection centre.</p>
              <button type="button" className="button-secondary" onClick={useLargest}>
                Use the largest junction
              </button>
            </div>
          ) : null}

          {warnings.length > 0 ? (
            <div className="warning-note" role="status">
              <strong>Intersection warning</strong>
              <ul>
                {warnings.map((warning) => (
                  <li key={warning}>{warning}</li>
                ))}
              </ul>
            </div>
          ) : null}

          {document !== null ? (
            <>
              <div className="arm-list-heading">
                <strong>Street arms</strong>
                <span className="muted">
                  One row per street. Excluded roads never enter phases, demand
                  or plans.
                </span>
              </div>

              {groups.length === 0 ? (
                <p className="muted">
                  Select at least one junction dot to list the streets that
                  touch it.
                </p>
              ) : (
                <ul className="arm-list">
                  {groups.map((group, index) => {
                    const excluded = group.mode === 'excluded'
                    return (
                      <li
                        key={group.pair}
                        className={excluded ? 'arm-row excluded' : 'arm-row'}
                      >
                        <div className="arm-row-head">
                          <span className="arm-arrow" aria-hidden="true">
                            {ARM_MODE_ARROWS[group.mode]}
                          </span>
                          <div>
                            <strong>{group.name?.trim() || group.pair}</strong>
                            <div className="muted arm-detail">
                              {armDetail(group, network)}
                            </div>
                          </div>
                          <span className="muted arm-mode-label">
                            {ARM_MODE_LABELS[group.mode]}
                          </span>
                        </div>

                        <div className="arm-controls">
                          <div className="editor-field">
                            <label htmlFor={`arm-name-${index}`}>
                              Street name
                            </label>
                            <input
                              id={`arm-name-${index}`}
                              type="text"
                              value={group.name ?? ''}
                              placeholder="e.g. X Street"
                              onChange={(event) =>
                                rename(group, event.target.value)
                              }
                              disabled={saving}
                            />
                          </div>

                          <div className="editor-field">
                            <label htmlFor={`arm-mode-${index}`}>
                              Direction and role
                            </label>
                            <select
                              id={`arm-mode-${index}`}
                              value={group.mode}
                              onChange={(event) =>
                                chooseMode(group, event.target.value as ArmMode)
                              }
                              disabled={saving}
                            >
                              <option value="two-way">Two-way</option>
                              <option value="entering">Entering only</option>
                              <option value="exiting">Exiting only</option>
                              {excluded ? (
                                <option value="excluded">Excluded</option>
                              ) : null}
                            </select>
                          </div>

                          <label className="arm-exclude" htmlFor={`arm-exclude-${index}`}>
                            <input
                              id={`arm-exclude-${index}`}
                              type="checkbox"
                              checked={excluded}
                              onChange={() =>
                                chooseMode(
                                  group,
                                  excluded ? 'two-way' : 'excluded',
                                )
                              }
                              disabled={saving}
                            />
                            Exclude
                          </label>
                        </div>
                      </li>
                    )
                  })}
                </ul>
              )}

              {internal.length > 0 ? (
                <p className="muted">
                  {internal.length} internal edge
                  {internal.length === 1 ? '' : 's'} between the selected dots
                  {internal.length === 1 ? ' is' : ' are'} hidden — part of the
                  junction, not a street arm.
                </p>
              ) : null}

              {note !== null ? (
                <p className="warning-note" role="status">
                  {note}
                </p>
              ) : null}

              <ErrorNote error={saveError} title="Could not save the intersection" />

              <div className="editor-actions">
                <button
                  type="button"
                  onClick={save}
                  disabled={saving || centre.length === 0}
                >
                  {saving ? (
                    <>
                      <span className="spinner" aria-hidden="true" />
                      Saving…
                    </>
                  ) : (
                    'Save intersection'
                  )}
                </button>
                <span className="muted">
                  Names, roles and phase order are saved together.
                </span>
              </div>
            </>
          ) : null}

          <div className="phase-preview" role="status">
            <strong>Phases that will run:</strong>{' '}
            {phaseNames === null
              ? 'save the intersection to preview them'
              : phaseNames.length === 0
                ? 'none — no entering arm is kept'
                : phaseNames.join(', ')}
          </div>
          <ErrorNote
            error={previewError}
            title="Could not load the phase preview"
          />
        </>
      ) : null}
    </section>
  )
}
