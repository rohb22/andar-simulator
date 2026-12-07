/**
 * One intersection on OpenStreetMap raster tiles (Task 4.3).
 *
 * - Edges: a `Polyline` per `Edge.shape`, stroked with `laneColor(lane_count)`
 *   and a hover tooltip carrying name / lanes / speed / one-way / id verbatim.
 * - Junctions: `CircleMarker`s; the TARGET junction (`project.junction_id`,
 *   falling back to the network's own `junction_id`) is larger, orange, and
 *   keeps its id visible in a permanent tooltip.
 * - Approach labels: the N/E/S/W text the backend attaches to the arms that
 *   touch the target junction, drawn as small `divIcon` markers at the
 *   polyline's half-length point (`edgeMidpoint`), not at the middle vertex.
 *
 * The view fits all edge shapes on load and refits whenever a refetched
 * network has different bounds (an edit in Task 4.4 bumps `network_version`).
 * Editor selection lives in NetworkPage: a clicked edge/junction is reported
 * through `onEdgeClick` / `onJunctionClick` and drawn highlighted.
 * Tiles are the public OSM raster service, so the attribution rendered by
 * `TileLayer` is required, same as `MapPicker`.
 */

import { useEffect, useMemo } from 'react'
import {
  CircleMarker,
  MapContainer,
  Marker,
  Polyline,
  TileLayer,
  Tooltip,
  useMap,
} from 'react-leaflet'
import * as L from 'leaflet'
import 'leaflet/dist/leaflet.css'

import type { Edge, NetworkGeometry } from '../api/types'
import {
  approachMarkers,
  laneColor,
  shapeBounds,
  type LonLat,
  type ShapeBounds,
} from '../lib/networkView'

/** Fallback view when a network has no edges to fit (Muntinlupa centre). */
const MUNTINLUPA: [number, number] = [14.4093, 121.0475]
const OSM_TILES = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png'
const OSM_ATTRIBUTION =
  '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'

/** Orange used only for the target junction (matches the app's accent). */
const TARGET_COLOR = '#c2410c'

/** Selection highlight for the edge/junction the editor is working on. */
const SELECTED_COLOR = '#7c3aed'

/** `[lon, lat]` (the API) → `[lat, lon]` (Leaflet). */
function toLatLng([lon, lat]: LonLat): [number, number] {
  return [lat, lon]
}

/**
 * The N/E/S/W badge. `label` is the backend's enum value (not free text), and
 * the map is non-interactive for these markers so they never block a click.
 */
function approachIcon(label: string): L.DivIcon {
  return L.divIcon({
    className: 'approach-label',
    html: label,
    iconSize: [20, 20],
    iconAnchor: [10, 10],
  })
}

/** `useMap()` child: fits the whole network once bounds are known. */
function FitBounds({ bounds }: { bounds: ShapeBounds | null }) {
  const map = useMap()

  useEffect(() => {
    if (bounds === null) return
    const corners: [[number, number], [number, number]] = [
      [bounds.minLat, bounds.minLon],
      [bounds.maxLat, bounds.maxLon],
    ]
    map.fitBounds(corners, { padding: [24, 24] })
  }, [map, bounds])

  return null
}

/** Hover tooltip body: the contract fields, nothing recomputed. */
function EdgeTooltipBody({ edge }: { edge: Edge }) {
  const name = edge.name.trim() === '' ? '(unnamed edge)' : edge.name
  return (
    <>
      <strong>{name}</strong>
      <br />
      {edge.lane_count} lane{edge.lane_count === 1 ? '' : 's'} ·{' '}
      {edge.speed_kmh} km/h
      <br />
      {edge.one_way ? 'one-way' : 'two-way'}
      <br />
      <code>{edge.id}</code>
      <br />
      <span className="muted">click to select for editing</span>
    </>
  )
}

interface NetworkMapProps {
  network: NetworkGeometry
  /** The project's selected junction; the network's own id when unknown. */
  targetJunctionId: string | null
  /** Selected by a map click; lifted to NetworkPage for the editor. */
  selectedEdgeId?: string | null
  selectedJunctionId?: string | null
  onEdgeClick?: (edgeId: string) => void
  onJunctionClick?: (junctionId: string) => void
}

export default function NetworkMap({
  network,
  targetJunctionId,
  selectedEdgeId = null,
  selectedJunctionId = null,
  onEdgeClick,
  onJunctionClick,
}: NetworkMapProps) {
  const targetId = targetJunctionId ?? network.junction_id

  // Recomputed only when the edge set changes (an edit re-fetch hands over a
  // new array), so FitBounds refits on a genuinely different network.
  const bounds = useMemo(
    () => shapeBounds(network.edges.map((edge) => edge.shape)),
    [network.edges],
  )
  const labels = useMemo(() => approachMarkers(network.edges), [network.edges])

  return (
    <MapContainer
      center={MUNTINLUPA}
      zoom={17}
      // Double-click zoom would fight with the future editor's map clicks.
      doubleClickZoom={false}
      className="network-map"
    >
      <TileLayer url={OSM_TILES} attribution={OSM_ATTRIBUTION} maxZoom={19} />
      <FitBounds bounds={bounds} />

      {network.edges.map((edge) => {
        const isSelected = edge.id === selectedEdgeId
        return (
          <Polyline
            key={edge.id}
            positions={edge.shape.map(toLatLng)}
            pathOptions={{
              className: 'network-edge',
              color: isSelected ? SELECTED_COLOR : laneColor(edge.lane_count),
              weight: isSelected ? 7 : 4,
              opacity: isSelected ? 1 : 0.85,
            }}
            eventHandlers={{
              click: () => {
                onEdgeClick?.(edge.id)
              },
            }}
          >
            <Tooltip sticky>
              <EdgeTooltipBody edge={edge} />
            </Tooltip>
          </Polyline>
        )
      })}

      {network.junctions.map((junction) => {
        const isTarget = junction.id === targetId
        const isSelected = junction.id === selectedJunctionId
        let pathOptions: L.PathOptions
        if (isSelected) {
          pathOptions = {
            className: 'network-junction',
            color: '#4c1d95',
            weight: 3,
            fillColor: SELECTED_COLOR,
            fillOpacity: 1,
          }
        } else if (isTarget) {
          pathOptions = {
            className: 'network-junction',
            color: '#7c2d12',
            weight: 2,
            fillColor: TARGET_COLOR,
            fillOpacity: 1,
          }
        } else {
          pathOptions = {
            className: 'network-junction',
            color: '#334155',
            weight: 1,
            fillColor: '#64748b',
            fillOpacity: 0.9,
          }
        }
        return (
          <CircleMarker
            key={junction.id}
            center={[junction.lat, junction.lon]}
            radius={isTarget || isSelected ? 9 : 4}
            pathOptions={pathOptions}
            eventHandlers={{
              click: () => {
                onJunctionClick?.(junction.id)
              },
            }}
          >
            <Tooltip
              permanent={isTarget || isSelected}
              direction="right"
              offset={[10, 0]}
              opacity={isTarget || isSelected ? 1 : 0.9}
            >
              <code>{junction.id}</code>
            </Tooltip>
          </CircleMarker>
        )
      })}

      {labels.map(({ edge, label, position }) => (
        <Marker
          key={`approach:${edge.id}`}
          position={toLatLng(position)}
          icon={approachIcon(label)}
          interactive={false}
        />
      ))}
    </MapContainer>
  )
}
