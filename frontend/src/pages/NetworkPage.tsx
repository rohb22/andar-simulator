/**
 * The Network tab (Tasks 4.3 + 4.4): `GET /projects/{id}/network` rendered on
 * a map, with the road editor and street curation docked below it. The map
 * honors the saved street definitions: only kept arms are drawn, with their
 * names, and one toggle reveals the original imported drawing.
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

import { useEffect, useMemo, useRef, useState } from 'react'

import { ApiError, getNetwork } from '../api/client'
import type { IntersectionDoc, NetworkGeometry } from '../api/types'
import Editor from '../components/Editor'
import ErrorNote from '../components/ErrorNote'
import IntersectionSetup from '../components/IntersectionSetup'
import NetworkMap from '../components/NetworkMap'
import { toggleCenter } from '../lib/intersectionView'
import {
  curatedEdgeView,
  LANE_LEGEND,
  shapeBounds,
} from '../lib/networkView'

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
  // The curated centre dots (Task C.4); null until the setup panel loads one.
  const [centerJunctionIds, setCenterJunctionIds] = useState<string[] | null>(
    null,
  )
  // The saved street definitions, reported by IntersectionSetup. The map uses
  // them to draw only the arms the phases actually run.
  const [curation, setCuration] = useState<IntersectionDoc | null>(null)
  // "Show original drawing" reveals every road again, including ones that were
  // excluded, so a missed lane can be found and named.
  const [showOriginal, setShowOriginal] = useState(false)
  // Bumped by "Focus on intersection" after the user pans away.
  const [focusToken, setFocusToken] = useState(0)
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
      setCenterJunctionIds(null)
      setCuration(null)
      setShowOriginal(false)
      setFocusToken(0)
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

  // Curated drawing: only kept arms touch the selected centre. `null` means
  // "draw the original network" (nothing curated yet, or the toggle is on).
  const curated = useMemo(() => {
    if (
      network === null ||
      curation === null ||
      centerJunctionIds === null ||
      centerJunctionIds.length === 0 ||
      showOriginal
    ) {
      return null
    }
    return curatedEdgeView(network.edges, curation, centerJunctionIds)
  }, [network, curation, centerJunctionIds, showOriginal])

  const drawnEdges = curated?.edges ?? network?.edges ?? []
  const armLabels = curated?.labels ?? null

  // The tooltip and the map label must say the same name: saved street name
  // first, then the OSM name / compass label handled inside NetworkMap.
  const edgeNames = useMemo(() => {
    const names: Record<string, string> = {}
    if (curation !== null) {
      for (const [edgeId, entry] of Object.entries(curation.edges)) {
        const name = entry.name?.trim() ?? ''
        if (name !== '') names[edgeId] = name
      }
    }
    return names
  }, [curation])

  const excludedEdgeIds = useMemo(() => {
    const ids = new Set<string>()
    if (curation !== null) {
      for (const [edgeId, entry] of Object.entries(curation.edges)) {
        if (entry.role === 'excluded') ids.add(edgeId)
      }
    }
    return ids
  }, [curation])

  // The chosen intersection, not the whole imported area. The focus button
  // uses this even while "Show original drawing" is on, so it always returns
  // to the crossing the operator picked.
  const focusBounds = useMemo(() => {
    if (network === null) return null
    const centre = new Set(centerJunctionIds ?? [])
    const shapes: Array<[number, number][]> = []
    if (curated !== null) {
      for (const edge of curated.edges) shapes.push(edge.shape)
    } else if (centre.size > 0) {
      for (const edge of network.edges) {
        if (centre.has(edge.from_junction) || centre.has(edge.to_junction)) {
          shapes.push(edge.shape)
        }
      }
    } else {
      for (const edge of network.edges) shapes.push(edge.shape)
    }
    for (const junction of network.junctions) {
      if (centre.has(junction.id)) {
        shapes.push([[junction.lon, junction.lat]])
      }
    }
    return shapeBounds(shapes)
  }, [network, curated, centerJunctionIds])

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
              <span className="legend-ring" aria-hidden="true" />
              intersection centre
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
                A diagonal arm is drawn but has no compass label. Name it in the
                intersection setup below and use its name (or{' '}
                <code>edge:&lt;id&gt;</code>) for demand.
              </p>
            </div>
          ) : null}

          <div className="map-toolbar">
            <button
              type="button"
              className="button-secondary"
              title="Fit the map back to the chosen intersection"
              onClick={() => setFocusToken((value) => value + 1)}
            >
              Focus on intersection
            </button>
            <button
              type="button"
              className="button-secondary"
              aria-pressed={showOriginal}
              onClick={() => setShowOriginal((value) => !value)}
            >
              {showOriginal ? 'Show only my intersection' : 'Show original drawing'}
            </button>
            {curated !== null ? (
              <span className="muted">
                {curated.edges.length} road
                {curated.edges.length === 1 ? '' : 's'} in your intersection ·{' '}
                {curated.hiddenCount} hidden
              </span>
            ) : (
              <span className="muted">
                Every road in the imported area is shown.
              </span>
            )}
          </div>

          <NetworkMap
            network={network}
            targetJunctionId={targetJunctionId}
            centerJunctionIds={centerJunctionIds}
            edges={drawnEdges}
            armLabels={armLabels}
            edgeNames={edgeNames}
            excludedEdgeIds={excludedEdgeIds}
            focusBounds={focusBounds}
            focusToken={focusToken}
            selectedEdgeId={selection?.kind === 'edge' ? selection.id : null}
            selectedJunctionId={
              selection?.kind === 'junction' ? selection.id : null
            }
            onEdgeClick={(edgeId) =>
              setSelection({ kind: 'edge', id: edgeId })
            }
            onJunctionClick={(junctionId) => {
              setSelection({ kind: 'junction', id: junctionId })
              setCenterJunctionIds((current) =>
                toggleCenter(
                  current ?? (targetJunctionId === null ? [] : [targetJunctionId]),
                  junctionId,
                ),
              )
            }}
          />

          <p className="map-help">
            Click junction dots to build the intersection centre; select a road
            or a dot to make corrections. Hover over a road to see its name,
            lanes, speed, and direction.
            {curated !== null
              ? ' Only the streets you kept are drawn — use “Show original drawing” if a lane is missing.'
              : ' “Show only my intersection” hides the other roads once you have named the streets.'}
          </p>

          <IntersectionSetup
            projectId={projectId}
            network={network}
            centerJunctionIds={centerJunctionIds}
            onCenterChange={setCenterJunctionIds}
            onCurationChange={setCuration}
            onSaved={() => setAttempt((value) => value + 1)}
          />

          <details className="advanced-panel" open={selection !== null}>
            <summary>
              <span>
                <strong>Correct road details</strong>
                <small>Lane count, speed, direction, and junction type</small>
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
