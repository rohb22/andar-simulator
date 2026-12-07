import { expect, it } from 'vitest'

import {
  advanceSelection,
  bboxAreaKm2,
  EMPTY_SELECTION,
  isBboxWithinAreaLimit,
  MAX_BBOX_AREA_KM2,
  normalizeBbox,
  type LatLon,
  type SelectionState,
} from './geo'

// The area numbers below were computed independently with the documented
// formula (Δlon * 111.32 * cos(mid_lat) by Δlat * 110.57). Hardcoding them
// keeps this test honest instead of re-running the implementation.

const CORNER_A: LatLon = { lat: 14.4093, lon: 121.0475 }
const CORNER_B: LatLon = { lat: 14.4103, lon: 121.0485 }

it('normalizes a bbox when the corners arrive in reverse order', () => {
  const bbox = normalizeBbox(CORNER_B, CORNER_A)

  expect(bbox).toEqual({
    min_lat: 14.4093,
    max_lat: 14.4103,
    min_lon: 121.0475,
    max_lon: 121.0485,
  })
  expect(normalizeBbox(CORNER_A, CORNER_B)).toEqual(bbox)
})

it('computes a known ~0.012 km² box at Muntinlupa', () => {
  const bbox = normalizeBbox(CORNER_A, CORNER_B)

  expect(bboxAreaKm2(bbox)).toBeCloseTo(0.01192, 5)
  expect(isBboxWithinAreaLimit(bbox)).toBe(true)
})

it('flags a box over the 0.5 km² limit', () => {
  const bbox = normalizeBbox(
    { lat: 14.405, lon: 121.0425 },
    { lat: 14.415, lon: 121.0525 },
  )

  expect(bboxAreaKm2(bbox)).toBeCloseTo(1.19214, 4)
  expect(bboxAreaKm2(bbox)).toBeGreaterThan(MAX_BBOX_AREA_KM2)
  expect(isBboxWithinAreaLimit(bbox)).toBe(false)
})

it('uses the mid-latitude for the longitude shrink (half the area at 60°N)', () => {
  const equator = normalizeBbox({ lat: 0, lon: 0 }, { lat: 0.001, lon: 0.001 })
  const north = normalizeBbox({ lat: 60, lon: 0 }, { lat: 60.001, lon: 0.001 })

  expect(bboxAreaKm2(equator)).toBeCloseTo(0.01231, 5)
  expect(bboxAreaKm2(north)).toBeCloseTo(0.00615, 5)
})

it('treats a degenerate box as zero area and not usable', () => {
  const samePoint = normalizeBbox(CORNER_A, CORNER_A)

  expect(bboxAreaKm2(samePoint)).toBe(0)
  expect(isBboxWithinAreaLimit(samePoint)).toBe(false)
})

it('turns two different clicks into a rectangle, in either corner order', () => {
  const firstClick = advanceSelection(EMPTY_SELECTION, CORNER_B)
  expect(firstClick.first).toEqual(CORNER_B)
  expect(firstClick.bbox).toBeNull()

  const secondClick = advanceSelection(firstClick, CORNER_A)
  expect(secondClick.bbox).toEqual(normalizeBbox(CORNER_A, CORNER_B))
})

it('ignores a second click on the same corner and keeps waiting for corner B', () => {
  const firstClick = advanceSelection(EMPTY_SELECTION, CORNER_A)
  const sameCorner = advanceSelection(firstClick, { ...CORNER_A })

  expect(sameCorner).toBe(firstClick)
  expect(sameCorner.bbox).toBeNull()
})

it('starts a fresh selection on the third click', () => {
  const withFirst: SelectionState = advanceSelection(EMPTY_SELECTION, CORNER_A)
  const complete = advanceSelection(withFirst, CORNER_B)
  const thirdClick = advanceSelection(complete, { lat: 14.42, lon: 121.06 })

  expect(thirdClick.first).toEqual({ lat: 14.42, lon: 121.06 })
  expect(thirdClick.bbox).toBeNull()
})
