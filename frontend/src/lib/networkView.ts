/**
 * Pure geometry/colour helpers for the network viewer (Task 4.3). No Leaflet
 * here: the map component only turns these numbers into layers, so the
 * fiddly bits (polyline half-length, bounds, lane colours) are unit-tested.
 *
 * Coordinate convention: an edge `shape` is the contract's
 * `[[lon, lat], ...]` (docs/api.md `NetworkGeometry`). Leaflet wants
 * `[lat, lon]`; the map component flips the pair at the boundary.
 */

import type { Edge, IntersectionDoc } from '../api/types'

/** One polyline vertex, `[lon, lat]`, as the API sends it. */
export type LonLat = [number, number]

/** A WGS84 bounding box in the field names the app uses elsewhere. */
export interface ShapeBounds {
  minLat: number
  maxLat: number
  minLon: number
  maxLon: number
}

/** Lane-count colours: one lane, two lanes, three or more. */
export const LANE_COLORS = {
  one: '#2563eb',
  two: '#16a34a',
  threePlus: '#b45309',
} as const

/**
 * Legend rows for the map, built from the same constants so the swatches and
 * the polylines can never drift apart.
 */
export const LANE_LEGEND: ReadonlyArray<{ label: string; color: string }> = [
  { label: '1 lane', color: LANE_COLORS.one },
  { label: '2 lanes', color: LANE_COLORS.two },
  { label: '3+ lanes', color: LANE_COLORS.threePlus },
]

/**
 * The stroke colour for an edge. `lane_count` is 1..8 in the contract; an
 * unexpected value (0, negative, fractional) falls back to the 1-lane colour
 * rather than inventing a category.
 */
export function laneColor(laneCount: number): string {
  if (laneCount >= 3) return LANE_COLORS.threePlus
  if (laneCount === 2) return LANE_COLORS.two
  return LANE_COLORS.one
}

/** Distinct colours for the CSV turn letters (used by later turn displays). */
export const TURN_LABEL_COLORS: Readonly<Record<'L' | 'T' | 'R', string>> = {
  L: '#c2410c',
  T: '#0b5cad',
  R: '#7e22ce',
}

/** Colour for a turn letter; anything that is not L/T/R gets a neutral grey. */
export function turnLabelColor(turn: string): string {
  const key = turn.trim().toUpperCase()
  if (key === 'L' || key === 'T' || key === 'R') return TURN_LABEL_COLORS[key]
  return '#4b5563'
}

/**
 * Smallest box containing every vertex of every shape, or `null` when there
 * is nothing to fit (no edges, or only empty shapes). `null` means "do not
 * call `fitBounds`" — an empty map keeps its default centre.
 */
export function shapeBounds(shapes: ReadonlyArray<ReadonlyArray<LonLat>>): ShapeBounds | null {
  let minLat = Number.POSITIVE_INFINITY
  let maxLat = Number.NEGATIVE_INFINITY
  let minLon = Number.POSITIVE_INFINITY
  let maxLon = Number.NEGATIVE_INFINITY
  let seen = false

  for (const shape of shapes) {
    for (const [lon, lat] of shape) {
      seen = true
      if (lat < minLat) minLat = lat
      if (lat > maxLat) maxLat = lat
      if (lon < minLon) minLon = lon
      if (lon > maxLon) maxLon = lon
    }
  }

  if (!seen) return null
  return { minLat, maxLat, minLon, maxLon }
}

/**
 * The point at half the *arc length* of a polyline, walking segment by
 * segment — NOT the vertex at the middle index. A 3-point shape whose second
 * segment is much longer than the first has its half-way point inside that
 * long segment, where a middle-index vertex would sit on the kink. Approach
 * labels use this point so the N/E/S/W text lands in the middle of the drawn
 * arm.
 *
 * Distances are planar degrees (lon and lat treated as a flat grid). Over one
 * intersection (≤0.5 km², AGENTS.md §11) the lon/lat shrink factor
 * cos(14.4°) ≈ 0.97 changes a segment's relative length by under 3%, which is
 * invisible for a text label. Anything more exact would need projected metres.
 *
 * Returns `null` for an empty shape; a 1-point shape returns that point.
 */
export function edgeMidpoint(shape: ReadonlyArray<LonLat>): LonLat | null {
  if (shape.length === 0) return null
  if (shape.length === 1) return shape[0]

  const segmentLengths: number[] = []
  let total = 0
  for (let index = 1; index < shape.length; index += 1) {
    const [lon0, lat0] = shape[index - 1]
    const [lon1, lat1] = shape[index]
    const length = Math.hypot(lon1 - lon0, lat1 - lat0)
    segmentLengths.push(length)
    total += length
  }

  // A degenerate (zero-length) shape: any vertex is the midpoint.
  if (total === 0) return shape[0]

  const half = total / 2
  let walked = 0
  for (let index = 0; index < segmentLengths.length; index += 1) {
    const length = segmentLengths[index]
    if (walked + length >= half) {
      const t = length === 0 ? 0 : (half - walked) / length
      const [lon0, lat0] = shape[index]
      const [lon1, lat1] = shape[index + 1]
      return [lon0 + (lon1 - lon0) * t, lat0 + (lat1 - lat0) * t]
    }
    walked += length
  }

  // Unreachable for finite coordinates; keeps the return type total.
  return shape[shape.length - 1]
}

/**
 * The edges that carry a backend approach label (`N`/`E`/`S`/`W`, present
 * only on the arms touching the selected junction) paired with their label
 * point. Kept pure so the component stays a render loop.
 */
export function approachMarkers(
  edges: ReadonlyArray<Edge>,
): Array<{ edge: Edge; label: string; position: LonLat }> {
  const markers: Array<{ edge: Edge; label: string; position: LonLat }> = []
  for (const edge of edges) {
    const label = edge.label
    if (label === undefined || label === '') continue
    const position = edgeMidpoint(edge.shape)
    if (position === null) continue
    markers.push({ edge, label, position })
  }
  return markers
}

/**
 * The name a road is called by on screen and in its hover tooltip.
 *
 * Priority is the operator's saved street name, then the OSM name, then the
 * compass label, then a readable edge id. The old tooltip used only the OSM
 * name and said "(unnamed edge)" even when the map label showed a saved name;
 * both now use this one rule so they can never disagree.
 */
export function edgeDisplayName(
  edge: Edge,
  curatedName?: string | null,
): string {
  const curated = curatedName?.trim() ?? ''
  if (curated !== '') return curated
  const osm = edge.name.trim()
  if (osm !== '') return osm
  if (edge.label !== undefined && edge.label !== '') {
    return `${edge.label} approach`
  }
  return `Road ${edge.id}`
}

/** One street-name pill on a kept arm, already positioned for Leaflet. */
export interface CuratedArmLabel {
  edgeId: string
  text: string
  position: LonLat
}

/** What the curated map draws: only kept arms, with one label per street. */
export interface CuratedEdgeView {
  edges: Edge[]
  labels: CuratedArmLabel[]
  /** Roads the curation removed from the drawing (excluded or not involved). */
  hiddenCount: number
}

/** `-201` → `201`; ids without the reverse prefix are their own pair key. */
function roadPairKey(edgeId: string): string {
  return edgeId.startsWith('-') ? edgeId.slice(1) : edgeId
}

/**
 * Apply the street curation to the map drawing.
 *
 * A road is kept when it touches one of the selected centre dots and its
 * curation role is `entering` or `exiting`. Everything else — driveways the
 * operator excluded, roads that belong to a different crossing, and internal
 * edges between centre dots — is hidden, so the map shows the intersection the
 * phases actually describe. One label is emitted per street pair (the
 * entering direction first) because a two-way street is one street to the
 * operator.
 *
 * An empty centre means "nothing curated yet": every edge is returned and the
 * caller draws its normal compass labels. The name falls back to the OSM street
 * name, then the compass label, then `road <pair>` — never an empty pill.
 */
export function curatedEdgeView(
  edges: ReadonlyArray<Edge>,
  document: IntersectionDoc,
  centerJunctionIds: ReadonlyArray<string>,
): CuratedEdgeView {
  const centre = new Set(centerJunctionIds)
  if (centre.size === 0) {
    return { edges: [...edges], labels: [], hiddenCount: 0 }
  }

  const kept: Edge[] = []
  const byPair = new Map<string, { edge: Edge; entering: boolean }>()

  for (const edge of edges) {
    const fromIn = centre.has(edge.from_junction)
    const toIn = centre.has(edge.to_junction)
    if (!fromIn && !toIn) continue
    if (fromIn && toIn) continue // internal edge, part of the junction itself

    const direction = toIn ? 'entering' : 'exiting'
    const role = document.edges[edge.id]?.role ?? direction
    if (role === 'excluded') continue

    kept.push(edge)
    const key = roadPairKey(edge.id)
    const current = byPair.get(key)
    if (current === undefined || (role === 'entering' && !current.entering)) {
      byPair.set(key, { edge, entering: role === 'entering' })
    }
  }

  const labels: CuratedArmLabel[] = []
  for (const { edge } of byPair.values()) {
    const position = edgeMidpoint(edge.shape)
    if (position === null) continue
    const text = edgeDisplayName(edge, document.edges[edge.id]?.name)
    labels.push({ edgeId: edge.id, text, position })
  }

  return {
    edges: kept,
    labels,
    hiddenCount: edges.length - kept.length,
  }
}
