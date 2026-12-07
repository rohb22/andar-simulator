/**
 * Bounding-box math for the create page: normalizing two map clicks into a
 * `BBox` and estimating its area.
 *
 * Area approximation — documented, good to a few percent at Muntinlupa:
 *
 *   width_km  = Δlon_deg * 111.32 km/deg * cos(mid_lat)
 *   height_km = Δlat_deg * 110.57 km/deg
 *
 * 111.32 km is the length of one degree of longitude at the equator, 110.57 km
 * the mean length of one degree of latitude, and the cosine shrinks the
 * longitude spacing as we move away from the equator. This is a flat
 * approximation (it ignores the slight ellipsoid variation), which is fine for
 * a client-side UX guard around one intersection.
 *
 * The backend re-checks the 0.5 km² limit and answers `AREA_TOO_LARGE`
 * (docs/api.md) — this module only keeps the submit button honest.
 */

import type { BBox } from '../api/types'

/** The API's hard limit for one intersection project (docs/api.md). */
export const MAX_BBOX_AREA_KM2 = 0.5

/** Length of one degree of longitude at the equator, km. */
export const KM_PER_DEG_LON_EQUATOR = 111.32

/** Mean length of one degree of latitude, km. */
export const KM_PER_DEG_LAT = 110.57

/** A WGS84 point as the map hands it to us. */
export interface LatLon {
  lat: number
  lon: number
}

/** Corners in any order in, a well-ordered `BBox` out (min/max on both axes). */
export function normalizeBbox(a: LatLon, b: LatLon): BBox {
  return {
    min_lat: Math.min(a.lat, b.lat),
    max_lat: Math.max(a.lat, b.lat),
    min_lon: Math.min(a.lon, b.lon),
    max_lon: Math.max(a.lon, b.lon),
  }
}

/**
 * Area of `bbox` in km², using the approximation documented at the top of this
 * file. A degenerate box (a point, or a line) is `0`; non-finite input is also
 * reported as `0` so a broken box can never pass the size guard.
 */
export function bboxAreaKm2(bbox: BBox): number {
  const midLatRad = (((bbox.min_lat + bbox.max_lat) / 2) * Math.PI) / 180
  const widthKm =
    Math.abs(bbox.max_lon - bbox.min_lon) *
    KM_PER_DEG_LON_EQUATOR *
    Math.cos(midLatRad)
  const heightKm = Math.abs(bbox.max_lat - bbox.min_lat) * KM_PER_DEG_LAT
  const area = widthKm * heightKm
  return Number.isFinite(area) ? area : 0
}

/** True when the box encloses real area and stays within the 0.5 km² limit. */
export function isBboxWithinAreaLimit(bbox: BBox): boolean {
  const area = bboxAreaKm2(bbox)
  return area > 0 && area <= MAX_BBOX_AREA_KM2
}

/**
 * The two-click selection state machine behind `MapPicker`.
 *
 * 1st click sets corner A. 2nd click sets corner B (any corner order) and
 * completes the rectangle. A 3rd click starts a new selection. Clicking the
 * same corner twice is treated as a misclick: state is unchanged and no box is
 * produced, so the user can just click a different second corner.
 */
export interface SelectionState {
  /** Corner A of the rectangle being drawn, null when complete/idle. */
  first: LatLon | null
  /** The finished rectangle, null until the second click. */
  bbox: BBox | null
}

/** No selection yet. */
export const EMPTY_SELECTION: SelectionState = { first: null, bbox: null }

/** Advance the two-click selection by one map click. Pure. */
export function advanceSelection(
  state: SelectionState,
  point: LatLon,
): SelectionState {
  if (state.bbox !== null || state.first === null) {
    return { first: point, bbox: null }
  }
  if (point.lat === state.first.lat && point.lon === state.first.lon) {
    return state
  }
  const bbox = normalizeBbox(state.first, point)
  if (bbox.min_lat === bbox.max_lat || bbox.min_lon === bbox.max_lon) {
    return state
  }
  return { first: null, bbox }
}
