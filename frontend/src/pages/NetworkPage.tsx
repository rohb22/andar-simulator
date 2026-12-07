/**
 * The Network tab (Tasks 4.3 + 4.4): `GET /projects/{id}/network` rendered on
 * a map, with the five-op editor docked below it.
 *
 * Shows `network_version` (proof a re-fetch after an edit is the edited
 * network), a legend for the lane-count colours / target junction / approach
 * labels / selection, and `NetworkMap`. API errors are rendered VERBATIM
 * through `ErrorNote` — including the client-side `NETWORK` ("backend
 * unreachable") envelope (AGENTS.md §7/§14).
 *
 * Map selection lives here: a click reports an edge or junction id, the map
 * highlights it, and `Editor` reads the same id. A successful Apply asks for a
 * network re-fetch (`attempt`), which bumps the displayed version and redraws.
 */

import { useEffect, useRef, useState } from 'react'

import { ApiError, getNetwork } from '../api/client'
import type { NetworkGeometry } from '../api/types'
import Editor from '../components/Editor'
import ErrorNote from '../components/ErrorNote'
import NetworkMap from '../components/NetworkMap'
import PhaseEditor from '../components/PhaseEditor'
import { LANE_LEGEND } from '../lib/networkView'

/** What a map click selected; the editor only ever sees one at a time. */
type Selection =
  | { kind: 'edge'; id: string }
  | { kind: 'junction'; id: string }

interface NetworkPageProps {
  projectId: string
  /** `project.junction_id` when loaded; otherwise the network's own choice. */
  targetJunctionId: string | null
}

export default function NetworkPage({
  projectId,
  targetJunctionId,
}: NetworkPageProps) {
  const [network, setNetwork] = useState<NetworkGeometry | null>(null)
  const [error, setError] = useState<unknown>(null)
  // Bumped by "Reload network" and by a successful edit (Task 4.4) so a fresh
  // edit is pulled in.
  const [attempt, setAttempt] = useState(0)
  // The edge or junction clicked on the map; one selection at a time.
  const [selection, setSelection] = useState<Selection | null>(null)
  // Which project the rendered network belongs to, so a re-fetch keeps the
  // map (and the editor's success note) on screen while the new body loads.
  const shownProject = useRef<string | null>(null)

  useEffect(() => {
    if (projectId === '') return
    let cancelled = false

    setError(null)
    if (shownProject.current !== projectId) {
      shownProject.current = projectId
      setNetwork(null)
      setSelection(null)
    }

    getNetwork(projectId)
      .then((body) => {
        if (!cancelled) setNetwork(body)
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(cause)
      })

    return () => {
      cancelled = true
    }
  }, [projectId, attempt])

  const backendUnreachable = error instanceof ApiError && error.code === 'NETWORK'
  const warnings = network?.warnings ?? []

  return (
    <section className="card tab-panel" role="tabpanel" aria-label="Network">
      <div className="page-heading">
        <div>
          <span className="eyebrow">Step 1 of 4</span>
          <h2>Review the intersection</h2>
          <p className="section-intro">
            Make sure the roads, lanes, and selected junction match the real location.
          </p>
        </div>
        {network !== null ? (
          <span className="status" title="Network version; an edit bumps it">
            Map version {network.network_version}
          </span>
        ) : null}
      </div>

      {backendUnreachable ? (
        <ErrorNote error={error} title="Backend unreachable" />
      ) : null}
      {error !== null && !backendUnreachable ? (
        <ErrorNote error={error} title="Could not load the network" />
      ) : null}

      {network === null && error === null ? (
        <p className="muted">Loading network…</p>
      ) : null}

      {network !== null ? (
        <>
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
              selected intersection
            </li>
            <li className="legend-item">
              <span className="legend-badge" aria-hidden="true">
                N
              </span>
              road direction
            </li>
            <li className="legend-item">
              <span
                className="legend-swatch"
                style={{ backgroundColor: '#7c3aed' }}
                aria-hidden="true"
              />
              selected road
            </li>
          </ul>

          {warnings.length > 0 ? (
            <div className="warning-note" role="status">
              <strong>Network warning</strong>
              <ul>
                {warnings.map((warning) => (
                  <li key={warning}>{warning}</li>
                ))}
              </ul>
              <p className="muted">
                A diagonal arm is drawn but cannot carry an approach label, so
                counts for this junction cannot be uploaded. Pick a 4-approach
                junction or edit the network.
              </p>
            </div>
          ) : null}

          <NetworkMap
            network={network}
            targetJunctionId={targetJunctionId}
            selectedEdgeId={selection?.kind === 'edge' ? selection.id : null}
            selectedJunctionId={
              selection?.kind === 'junction' ? selection.id : null
            }
            onEdgeClick={(edgeId) =>
              setSelection({ kind: 'edge', id: edgeId })
            }
            onJunctionClick={(junctionId) =>
              setSelection({ kind: 'junction', id: junctionId })
            }
          />

          <p className="map-help">
            Select a road or the center point to make corrections. Hover over a
            road to see its lane count, speed, and direction.
          </p>

          <PhaseEditor projectId={projectId} network={network} />

          <details className="advanced-panel" open={selection !== null}>
            <summary>
              <span>
                <strong>Correct road details</strong>
                <small>Lane count, speed, direction, turns, and junction type</small>
              </span>
            </summary>
            <Editor
              projectId={projectId}
              network={network}
              selectedEdgeId={selection?.kind === 'edge' ? selection.id : null}
              selectedJunctionId={selection?.kind === 'junction' ? selection.id : null}
              onNetworkUpdated={() => setAttempt((value) => value + 1)}
            />
          </details>

          <button
            type="button"
            className="button-secondary"
            onClick={() => setAttempt((value) => value + 1)}
          >
            Refresh map
          </button>
        </>
      ) : null}
    </section>
  )
}
