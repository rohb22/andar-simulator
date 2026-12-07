/**
 * The phase editor (addendum Task P.5): the single-approach phase plan of the
 * selected junction, in rotation order.
 *
 * What is editable is deliberately minimal (addendum, v1): a name per phase and
 * the order of the phases. The movements are read-only — every phase serves
 * exactly ONE approach (one `from_edge`), and one approach green at a time is
 * what makes the rotation safe by construction. Reassigning movements or
 * merging approaches is future work, not an editor control.
 *
 * `Save phases` posts the FULL list (`POST /projects/{id}/phases` replaces the
 * stored plan), never a delta. The response's list and warnings are rendered
 * as returned; the optimizer and the plan pages use that order on their next
 * run (AGENTS.md §14: no silent fallbacks, no client-side rewording).
 */

import { useEffect, useMemo, useState } from 'react'

import { ApiError, getPhases, savePhases } from '../api/client'
import type {
  NetworkGeometry,
  PhasePlanEntry,
  PhasesResponse,
} from '../api/types'
import {
  phaseNameDefault,
  reorder,
  savePayload,
  turnText,
} from '../lib/phaseView'
import ErrorNote from './ErrorNote'

interface PhaseEditorProps {
  projectId: string
  /** The rendered network: supplies the real turns and approach labels. */
  network: NetworkGeometry
}

/**
 * The phase's approach name when the API sent none: the compass approach label
 * ("Northbound") or "Arm <edge-id>" for an unlabelled/diagonal arm. Mirrors the
 * backend's own default naming (docs/api.md).
 */
function defaultPhaseName(
  phase: PhasePlanEntry,
  network: NetworkGeometry,
): string {
  const fromEdge = phase.movements[0]?.[0] ?? ''
  const label = network.edges.find((edge) => edge.id === fromEdge)?.label ?? ''
  return phaseNameDefault(label.trim() === '' ? fromEdge : label)
}

function withNames(
  phases: ReadonlyArray<PhasePlanEntry>,
  network: NetworkGeometry,
): PhasePlanEntry[] {
  return phases.map((phase) =>
    phase.name.trim() === ''
      ? { ...phase, name: defaultPhaseName(phase, network) }
      : phase,
  )
}

export default function PhaseEditor({ projectId, network }: PhaseEditorProps) {
  const [response, setResponse] = useState<PhasesResponse | null>(null)
  const [phases, setPhases] = useState<PhasePlanEntry[]>([])
  const [stored, setStored] = useState<PhasePlanEntry[]>([])
  const [loaded, setLoaded] = useState(false)
  const [loadError, setLoadError] = useState<unknown>(null)
  const [attempt, setAttempt] = useState(0)

  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<unknown>(null)
  const [saved, setSaved] = useState<PhasesResponse | null>(null)

  useEffect(() => {
    if (projectId === '') return
    let cancelled = false

    setLoaded(false)
    setLoadError(null)
    setResponse(null)

    getPhases(projectId)
      .then((body) => {
        if (cancelled) return
        const named = withNames(body.phases, network)
        setResponse(body)
        setPhases(named)
        setStored(named)
        setLoaded(true)
      })
      .catch((cause: unknown) => {
        if (!cancelled) setLoadError(cause)
      })

    return () => {
      cancelled = true
    }
    // `network` is stable for a loaded project; the id/attempt drive a refetch.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId, attempt])

  const turns = useMemo(() => {
    const byMovement = new Map<string, string>()
    for (const turn of network.turns) {
      byMovement.set(
        `${turn.from_edge}|${turn.to_edge}`,
        turnText(turn),
      )
    }
    return byMovement
  }, [network.turns])

  const changed = useMemo(
    () => JSON.stringify(savePayload(phases)) !== JSON.stringify(savePayload(stored)),
    [phases, stored],
  )
  const blankName = phases.some((phase) => phase.name.trim() === '')
  const warnings = response?.warnings ?? []
  const unassigned = response?.unassigned ?? []

  function movementText([fromEdge, toEdge]: [string, string]): string {
    return turns.get(`${fromEdge}|${toEdge}`) ?? `${fromEdge}→${toEdge}`
  }

  function clearFeedback() {
    setSaveError(null)
    setSaved(null)
  }

  function rename(index: number, name: string) {
    setPhases((list) =>
      list.map((phase, position) =>
        position === index ? { ...phase, name } : phase,
      ),
    )
    clearFeedback()
  }

  function move(index: number, delta: number) {
    setPhases((list) => reorder(list, index, delta))
    clearFeedback()
  }

  async function save() {
    if (saving || !changed || blankName) return

    setSaving(true)
    setSaveError(null)
    setSaved(null)
    try {
      const result = await savePhases(projectId, savePayload(phases))
      setResponse(result)
      setPhases(result.phases)
      setStored(result.phases)
      setSaved(result)
    } catch (cause) {
      // Rendered verbatim (message + details) by ErrorNote; the local order and
      // names are left exactly as they were — nothing was persisted.
      setSaveError(cause)
    } finally {
      setSaving(false)
    }
  }

  const notFound = loadError instanceof ApiError && loadError.code === 'NOT_FOUND'

  return (
    <section className="card phase-editor" aria-label="Signal phases">
      <div className="page-heading">
        <div>
          <h3>Signal phases</h3>
          <p className="muted">
            One approach per phase, in this order. Name each phase the way an
            enforcer would say it, then save.
          </p>
        </div>
        {response !== null ? (
          <span className="status">
            {response.source === 'default' ? 'default plan' : 'saved plan'}
          </span>
        ) : null}
      </div>

      <p className="muted">
        Only one approach is green at a time, so there is no opposing green to
        conflict with — every listed turn is safe to release. The optimizer
        splits the cycle across these phases by demand.
      </p>

      {loaded && response !== null && response.source === 'default' ? (
        <p className="note" role="status">
          <strong>Default plan.</strong> This is one phase per approach; save it
          (renamed or reordered) to make it the project&apos;s stored plan.
        </p>
      ) : null}

      {loadError !== null ? (
        <>
          <ErrorNote error={loadError} title="Could not load the phase plan" />
          {notFound ? (
            <p className="muted">
              The phase plan appears once the project&apos;s network is built.
            </p>
          ) : (
            <button
              type="button"
              className="button-secondary"
              onClick={() => setAttempt((value) => value + 1)}
            >
              Retry loading phases
            </button>
          )}
        </>
      ) : null}

      {!loaded && loadError === null ? (
        <p className="muted">Loading the phase plan…</p>
      ) : null}

      {loaded ? (
        <>
          {phases.length === 0 ? (
            <p className="muted">
              The junction has no approach with a real movement, so it has no
              green phase.
            </p>
          ) : (
            <ol className="phase-list">
              {phases.map((phase, index) => {
                const labels = phase.movements.map(movementText)
                return (
                  <li className="phase-row" key={phase.id}>
                    <div className="phase-row-header">
                      <strong className="phase-order">Phase {index + 1}</strong>
                      <label
                        className="sr-only"
                        htmlFor={`phase-name-${phase.id}`}
                      >
                        Phase {index + 1} name
                      </label>
                      <input
                        className="phase-name-input"
                        id={`phase-name-${phase.id}`}
                        type="text"
                        value={phase.name}
                        onChange={(event) => rename(index, event.target.value)}
                        disabled={saving}
                      />
                      <div className="phase-actions">
                        <button
                          type="button"
                          className="button-secondary"
                          onClick={() => move(index, -1)}
                          disabled={saving || index === 0}
                          aria-label={`Move phase ${index + 1} up`}
                          title="Move up"
                        >
                          ↑
                        </button>
                        <button
                          type="button"
                          className="button-secondary"
                          onClick={() => move(index, 1)}
                          disabled={saving || index === phases.length - 1}
                          aria-label={`Move phase ${index + 1} down`}
                          title="Move down"
                        >
                          ↓
                        </button>
                      </div>
                    </div>
                    <p className="phase-movements muted">
                      {labels.length === 0
                        ? 'No movements — a phase must serve at least one.'
                        : labels.join(' · ')}
                    </p>
                  </li>
                )
              })}
            </ol>
          )}

          {unassigned.length > 0 ? (
            <div className="warning-note" role="status">
              <strong>Unassigned movements — never green</strong>
              <ul>
                {unassigned.map((movement, index) => (
                  <li key={`${movement[0]}|${movement[1]}|${index}`}>
                    {movementText(movement)}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {warnings.length > 0 ? (
            <div className="warning-note" role="status">
              <strong>Phase plan warning</strong>
              <ul>
                {warnings.map((warning, index) => (
                  <li key={`${index}:${warning}`}>{warning}</li>
                ))}
              </ul>
            </div>
          ) : null}

          {blankName ? (
            <p className="warning-note" role="status">
              Every phase needs a name before it can be saved.
            </p>
          ) : null}

          <div className="editor-actions">
            <button
              type="button"
              onClick={save}
              disabled={saving || !changed || blankName}
            >
              {saving ? (
                <>
                  <span className="spinner" aria-hidden="true" />
                  Saving…
                </>
              ) : (
                'Save phases'
              )}
            </button>
            <span className="muted">
              {changed
                ? 'Changes have not been saved yet'
                : 'Phase plan is up to date'}
            </span>
          </div>

          <ErrorNote error={saveError} title="Could not save the phases" />

          {saved !== null ? (
            <div className="note" role="status">
              <p>
                <strong>Phases saved.</strong> The optimizer and the plans use
                this order.
              </p>
              <p className="muted">
                {saved.phases.map((phase) => phase.name).join(' → ')}
              </p>
            </div>
          ) : null}
        </>
      ) : null}
    </section>
  )
}
