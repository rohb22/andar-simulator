/**
 * A clean, printable schematic of the saved intersection.
 *
 * The print cover must not depend on OSM tiles: tiles can be missing when the
 * operator prints offline, they are coloured and attribution-heavy, and a
 * raster screenshot loses detail. This module turns the same network geometry
 * the viewer uses into a small black-and-white SVG instead.
 *
 * It is pure (lon/lat in, SVG coordinates out) so the cover page stays a render
 * loop. The projection is a local equirectangular one: longitude is scaled by
 * cos(mid-latitude) so a metre east and a metre north look the same length over
 * one intersection.
 */

import type { IntersectionDoc, NetworkGeometry } from '../api/types'
import {
  approachMarkers,
  curatedEdgeView,
  shapeBounds,
  type LonLat,
} from './networkView'

export interface PlanMapEdge {
  id: string
  points: string
}

export interface PlanMapLabel {
  edgeId: string
  text: string
  x: number
  y: number
}

export interface PlanMapCentre {
  id: string
  x: number
  y: number
}

export interface PlanMap {
  viewBox: string
  edges: PlanMapEdge[]
  labels: PlanMapLabel[]
  centres: PlanMapCentre[]
}

const MAP_WIDTH = 620
const MAP_HEIGHT = 300
const PADDING = 24
const MIN_SPAN_DEGREES = 1e-6

/** Project one lon/lat into the SVG box. */
function projector(bounds: {
  minLat: number
  maxLat: number
  minLon: number
  maxLon: number
}): (point: LonLat) => { x: number; y: number } {
  const midLat = (bounds.minLat + bounds.maxLat) / 2
  const cosLat = Math.max(Math.cos((midLat * Math.PI) / 180), 0.01)
  const spanX = Math.max(
    (bounds.maxLon - bounds.minLon) * cosLat,
    MIN_SPAN_DEGREES,
  )
  const spanY = Math.max(bounds.maxLat - bounds.minLat, MIN_SPAN_DEGREES)
  const scale = Math.min(
    (MAP_WIDTH - PADDING * 2) / spanX,
    (MAP_HEIGHT - PADDING * 2) / spanY,
  )
  const offsetX = (MAP_WIDTH - spanX * scale) / 2
  const offsetY = (MAP_HEIGHT - spanY * scale) / 2

  return ([lon, lat]) => ({
    x: offsetX + (lon - bounds.minLon) * cosLat * scale,
    y: offsetY + (bounds.maxLat - lat) * scale,
  })
}

/**
 * Build the printable schematic. Kept arms and their saved names are used when
 * a curation exists; otherwise the full imported geometry and its compass
 * labels are drawn.
 */
export function buildPlanMap(
  network: NetworkGeometry,
  document: IntersectionDoc | null,
): PlanMap {
  const centreIds = document?.center_junctions ?? []
  const curated =
    document !== null && centreIds.length > 0
      ? curatedEdgeView(network.edges, document, centreIds)
      : null
  const edges = curated?.edges ?? network.edges

  const shapes = edges.map((edge) => edge.shape)
  for (const junction of network.junctions) {
    if (centreIds.includes(junction.id)) {
      shapes.push([[junction.lon, junction.lat]])
    }
  }
  const bounds = shapeBounds(shapes)
  if (bounds === null) {
    return { viewBox: `0 0 ${MAP_WIDTH} ${MAP_HEIGHT}`, edges: [], labels: [], centres: [] }
  }

  const project = projector(bounds)
  const drawnEdges: PlanMapEdge[] = []
  for (const edge of edges) {
    if (edge.shape.length === 0) continue
    const points = edge.shape
      .map((point) => {
        const { x, y } = project(point)
        return `${x.toFixed(1)},${y.toFixed(1)}`
      })
      .join(' ')
    drawnEdges.push({ id: edge.id, points })
  }

  const labels: PlanMapLabel[] = []
  if (curated !== null) {
    for (const label of curated.labels) {
      const { x, y } = project(label.position)
      labels.push({ edgeId: label.edgeId, text: label.text, x, y })
    }
  } else {
    for (const marker of approachMarkers(edges)) {
      const { x, y } = project(marker.position)
      labels.push({
        edgeId: marker.edge.id,
        text: marker.label,
        x,
        y,
      })
    }
  }

  const centres = network.junctions
    .filter((junction) => centreIds.includes(junction.id))
    .map((junction) => {
      const { x, y } = project([junction.lon, junction.lat])
      return { id: junction.id, x, y }
    })

  return {
    viewBox: `0 0 ${MAP_WIDTH} ${MAP_HEIGHT}`,
    edges: drawnEdges,
    labels,
    centres,
  }
}
