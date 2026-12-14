/**
 * One intersection on OpenStreetMap raster tiles (Task 4.3).
 *
 * - Edges: a `Polyline` per `Edge.shape`, stroked with `laneColor(lane_count)`
 *   and a hover tooltip carrying name / lanes / speed / one-way / id verbatim.
 * - Junctions: `CircleMarker`s. The curated centre dots (`centerJunctionIds`,
 *   Task C.4) get a blue fill and dark ring and stay labelled; every other dot
 *   is small. When no centre is supplied, the TARGET junction
 *   (`project.junction_id`, falling back to the network's own `junction_id`) is
 *   larger, orange, and keeps its id visible — the viewer's original fallback.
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
  edgeDisplayName,
  laneColor,
  shapeBounds,
  type CuratedArmLabel,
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

/** The curated centre (Task C.4): blue fill, dark ring. */
const CENTRE_COLOR = '#0b5cad'
const CENTRE_RING_COLOR = '#063a6b'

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

/** Escape a street name before it goes into a `divIcon`'s HTML string. */
function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (character) => {
    switch (character) {
      case '&':
        return '&amp;'
      case '<':
        return '&lt;'
      case '>':
        return '&gt;'
      case '"':
        return '&quot;'
      default:
        return '&#39;'
    }
  })
}

/**
 * The street-name pill on a kept arm. Unlike the small compass circle it has
 * no fixed width: the CSS lets it grow with the name.
 */
function armIcon(text: string): L.DivIcon {
  return L.divIcon({
    className: 'arm-label-anchor',
    // The outer element stays at the edge midpoint (Leaflet owns its
    // transform); the pill inside is centred on it by CSS.
    html: `<span class="arm-label">${escapeHtml(text)}</span>`,
    iconSize: [0, 0],
    iconAnchor: [0, 0],
  })
}

/**
 * `useMap()` child: fits the network once bounds are known, and fits the
 * chosen intersection again whenever `focusToken` changes (the "Focus on
 * intersection" button). Leaflet's map object is imperative, so the token is
 * the smallest way to ask it to recentre without exposing the map instance.
 */
function FitBounds({
  bounds,
  focusBounds = null,
  focusToken = 0,
}: {
  bounds: ShapeBounds | null
  focusBounds?: ShapeBounds | null
  focusToken?: number
}) {
  const map = useMap()

  useEffect(() => {
    // On the first fit use the drawn edges; a focus request uses the chosen
    // intersection's own bounds even while the original drawing is open.
    const target = focusToken > 0 ? (focusBounds ?? bounds) : bounds
    if (target === null) return
    const corners: [[number, number], [number, number]] = [
      [target.minLat, target.minLon],
      [target.maxLat, target.maxLon],
    ]
    map.fitBounds(corners, { padding: [24, 24] })
  }, [map, bounds, focusBounds, focusToken])

  return null
}

interface EdgeTooltipProps {
  edge: Edge
  /** The saved street name for this edge, when there is one. */
  curatedName?: string | null
  /** True when the curation excludes the road from the intersection. */
  excluded?: boolean
}

/** Hover tooltip body: the same name the map label uses, plus edge details. */
function EdgeTooltipBody({ edge, curatedName, excluded }: EdgeTooltipProps) {
  const name = edgeDisplayName(edge, curatedName)
  const compass =
    edge.label !== undefined && edge.label !== '' && name !== `${edge.label} approach`
      ? `${edge.label} approach`
      : null
  return (
    <>
      <strong>{name}</strong>
      {compass !== null ? (
        <>
          <br />
          <span className="muted">{compass}</span>
        </>
      ) : null}
      <br />
      {edge.lane_count} lane{edge.lane_count === 1 ? '' : 's'} ·{' '}
      {edge.speed_kmh} km/h
      <br />
      {edge.one_way ? 'one-way' : 'two-way'}
      <br />
      <code>{edge.id}</code>
      {excluded === true ? (
        <>
          <br />
          <span className="warning">Not part of your intersection</span>
        </>
      ) : null}
      <br />
      <span className="muted">click to select for editing</span>
    </>
  )
}

interface NetworkMapProps {
  network: NetworkGeometry
  /** The project's selected junction; the network's own id when unknown. */
  targetJunctionId: string | null
  /**
   * The curated centre (Task C.4). When this prop is supplied — even empty —
   * those dots get the centre ring and the target-junction fallback is off.
   */
  centerJunctionIds?: string[] | null
  /**
   * The roads to draw. Omitted = every network edge (the original drawing);
   * NetworkPage passes only the kept arms when a curation is applied.
   */
  edges?: ReadonlyArray<Edge>
  /**
   * Street-name labels for the curated view. Omitted or `null` = derive the
   * normal compass labels from the drawn edges.
   */
  armLabels?: ReadonlyArray<CuratedArmLabel> | null
  /** Saved street names by edge id, used by the hover tooltip. */
  edgeNames?: Readonly<Record<string, string>> | null
  /** Edges the curation excludes; the tooltip says so in the original view. */
  excludedEdgeIds?: ReadonlySet<string> | null
  /** The chosen intersection's bounds for the "Focus on intersection" button. */
  focusBounds?: ShapeBounds | null
  /** Incremented by the focus button; 0 means the initial fit only. */
  focusToken?: number
  /** Selected by a map click; lifted to NetworkPage for the editor. */
  selectedEdgeId?: string | null
  selectedJunctionId?: string | null
  onEdgeClick?: (edgeId: string) => void
  onJunctionClick?: (junctionId: string) => void
}

export default function NetworkMap({
  network,
  targetJunctionId,
  centerJunctionIds = null,
  edges = network.edges,
  armLabels = null,
  edgeNames = null,
  excludedEdgeIds = null,
  focusBounds = null,
  focusToken = 0,
  selectedEdgeId = null,
  selectedJunctionId = null,
  onEdgeClick,
  onJunctionClick,
}: NetworkMapProps) {
  const targetId = targetJunctionId ?? network.junction_id
  const centre = useMemo(
    () => (centerJunctionIds === null ? null : new Set(centerJunctionIds)),
    [centerJunctionIds],
  )

  // Recomputed only when the drawn edge set changes (an edit or a curation),
  // so FitBounds refits on a genuinely different view.
  const bounds = useMemo(
    () => shapeBounds(edges.map((edge) => edge.shape)),
    [edges],
  )
  const markers = useMemo(() => {
    if (armLabels !== null) {
      return armLabels.map((label) => ({
        key: `arm:${label.edgeId}`,
        text: label.text,
        position: label.position,
        kind: 'name' as const,
      }))
    }
    return approachMarkers(edges).map((marker) => ({
      key: `approach:${marker.edge.id}`,
      text: marker.label,
      position: marker.position,
      kind: 'compass' as const,
    }))
  }, [armLabels, edges])

  return (
    <MapContainer
      center={MUNTINLUPA}
      zoom={17}
      // Double-click zoom would fight with the future editor's map clicks.
      doubleClickZoom={false}
      className="network-map"
    >
      <TileLayer url={OSM_TILES} attribution={OSM_ATTRIBUTION} maxZoom={19} />
      <FitBounds
        bounds={bounds}
        focusBounds={focusBounds}
        focusToken={focusToken}
      />

      {edges.map((edge) => {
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
              <EdgeTooltipBody
                edge={edge}
                curatedName={edgeNames?.[edge.id]}
                excluded={excludedEdgeIds?.has(edge.id) ?? false}
              />
            </Tooltip>
          </Polyline>
        )
      })}

      {network.junctions.map((junction) => {
        const isCentre = centre?.has(junction.id) ?? false
        // The target fallback only applies when no curation centre is supplied:
        // once the user picks dots, the picked dots are the intersection.
        const isTarget = centre === null && junction.id === targetId
        const isSelected = junction.id === selectedJunctionId && !isCentre
        let pathOptions: L.PathOptions
        let radius = 4
        if (isCentre) {
          radius = 11
          pathOptions = {
            className: 'network-junction',
            color: CENTRE_RING_COLOR,
            weight: 4,
            fillColor: CENTRE_COLOR,
            fillOpacity: 1,
          }
        } else if (isSelected) {
          radius = 9
          pathOptions = {
            className: 'network-junction',
            color: '#4c1d95',
            weight: 3,
            fillColor: SELECTED_COLOR,
            fillOpacity: 1,
          }
        } else if (isTarget) {
          radius = 9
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
            radius={radius}
            pathOptions={pathOptions}
            eventHandlers={{
              click: () => {
                onJunctionClick?.(junction.id)
              },
            }}
          >
            <Tooltip
              permanent={isCentre || isTarget || isSelected}
              direction="right"
              offset={[10, 0]}
              opacity={isCentre || isTarget || isSelected ? 1 : 0.9}
            >
              <code>{junction.id}</code>
            </Tooltip>
          </CircleMarker>
        )
      })}

      {markers.map((marker) => (
        <Marker
          key={marker.key}
          position={toLatLng(marker.position)}
          icon={
            marker.kind === 'name'
              ? armIcon(marker.text)
              : approachIcon(marker.text)
          }
          interactive={false}
        />
      ))}
    </MapContainer>
  )
}
