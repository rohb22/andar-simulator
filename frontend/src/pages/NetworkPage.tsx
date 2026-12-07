/**
 * The Network tab (Task 4.3): `GET /projects/{id}/network` rendered on a map.
 *
 * Shows `network_version` (proof a re-fetch after an edit is the edited
 * network), a legend for the lane-count colours / target junction / approach
 * labels, and `NetworkMap`. API errors are rendered VERBATIM through
 * `ErrorNote` — including the client-side `NETWORK` ("backend unreachable")
 * envelope (AGENTS.md §7/§14).
 *
 * Read-only by design: the five edit operations are Task 4.4's job.
 */

import { useEffect, useState } from 'react'

import { ApiError, getNetwork } from '../api/client'
import type { NetworkGeometry } from '../api/types'
import ErrorNote from '../components/ErrorNote'
import NetworkMap from '../components/NetworkMap'
import { LANE_LEGEND } from '../lib/networkView'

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
  // Bumped by "Reload network" so a fresh edit (Task 4.4) can be pulled in.
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (projectId === '') return
    let cancelled = false

    setNetwork(null)
    setError(null)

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

  return (
    <section className="card tab-panel" role="tabpanel" aria-label="Network">
      <div className="page-heading">
        <h2>Network</h2>
        {network !== null ? (
          <span className="status" title="Network version; an edit bumps it">
            network v{network.network_version}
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
          <p className="muted">
            {network.edges.length} edge
            {network.edges.length === 1 ? '' : 's'} · {network.junctions.length}{' '}
            junction{network.junctions.length === 1 ? '' : 's'} · target
            junction <code>{targetJunctionId ?? network.junction_id}</code>
          </p>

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
              target junction
            </li>
            <li className="legend-item">
              <span className="legend-badge" aria-hidden="true">
                N
              </span>
              approach (N/E/S/W at the arm midpoint)
            </li>
          </ul>

          <NetworkMap network={network} targetJunctionId={targetJunctionId} />

          <p className="muted">
            Hover an edge for its name, lanes, speed and direction. Colours
            encode lane count only; vehicles follow SUMO&rsquo;s standard
            lane-based model.
          </p>

          <button
            type="button"
            onClick={() => setAttempt((value) => value + 1)}
          >
            Reload network
          </button>
        </>
      ) : null}
    </section>
  )
}
