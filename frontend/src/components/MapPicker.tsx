/**
 * Two-click bounding-box picker on OpenStreetMap raster tiles.
 *
 * Click corner A, then corner B (any order) → a rectangle is drawn and the
 * normalized bbox is reported to the parent. The area guard is UX only: the
 * backend re-checks the 0.5 km² limit and can answer `AREA_TOO_LARGE`
 * (docs/api.md). Tiles are the public OSM raster service, which requires the
 * "© OpenStreetMap contributors" attribution rendered by `TileLayer` below.
 */

import { useState } from 'react'
import {
  CircleMarker,
  MapContainer,
  Rectangle,
  TileLayer,
  useMapEvents,
} from 'react-leaflet'
import 'leaflet/dist/leaflet.css'

import type { BBox } from '../api/types'
import {
  advanceSelection,
  bboxAreaKm2,
  EMPTY_SELECTION,
  MAX_BBOX_AREA_KM2,
  type LatLon,
  type SelectionState,
} from '../lib/geo'

/** Muntinlupa city centre, the default view for this project. */
const MUNTINLUPA: [number, number] = [14.4093, 121.0475]
const OSM_TILES = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png'
const OSM_ATTRIBUTION =
  '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'

interface MapPickerProps {
  /** Reports every selection change; null when cleared. */
  onChange: (bbox: BBox | null) => void
}

/** Turns Leaflet click events into plain `LatLon` values for the parent. */
function ClickCatcher({ onPick }: { onPick: (point: LatLon) => void }) {
  useMapEvents({
    click(event) {
      onPick({ lat: event.latlng.lat, lon: event.latlng.lng })
    },
  })
  return null
}

function formatArea(areaKm2: number): string {
  return areaKm2 < 0.01
    ? `${areaKm2.toFixed(4)} km²`
    : `${areaKm2.toFixed(3)} km²`
}

export default function MapPicker({ onChange }: MapPickerProps) {
  const [selection, setSelection] = useState<SelectionState>(EMPTY_SELECTION)

  function pick(point: LatLon) {
    const next = advanceSelection(selection, point)
    if (next === selection) return
    setSelection(next)
    if (next.bbox !== selection.bbox) onChange(next.bbox)
  }

  function clear() {
    setSelection(EMPTY_SELECTION)
    onChange(null)
  }

  const areaKm2 = selection.bbox === null ? 0 : bboxAreaKm2(selection.bbox)
  const tooLarge = selection.bbox !== null && areaKm2 > MAX_BBOX_AREA_KM2

  return (
    <div className="map-picker-panel">
      <MapContainer
        center={MUNTINLUPA}
        zoom={15}
        /* Double-click zoom would fire two selection clicks at once. */
        doubleClickZoom={false}
        className="map-picker"
      >
        <TileLayer
          url={OSM_TILES}
          attribution={OSM_ATTRIBUTION}
          maxZoom={19}
        />
        <ClickCatcher onPick={pick} />
        {selection.first !== null ? (
          <CircleMarker
            center={[selection.first.lat, selection.first.lon]}
            radius={5}
            pathOptions={{ color: '#c2410c', fillColor: '#c2410c' }}
          />
        ) : null}
        {selection.bbox !== null ? (
          <Rectangle
            bounds={[
              [selection.bbox.min_lat, selection.bbox.min_lon],
              [selection.bbox.max_lat, selection.bbox.max_lon],
            ]}
            pathOptions={{
              color: '#c2410c',
              weight: 2,
              fillColor: '#c2410c',
              fillOpacity: 0.12,
            }}
          />
        ) : null}
      </MapContainer>

      <p className="muted">
        {selection.bbox !== null
          ? `Selected area: ${formatArea(areaKm2)}.`
          : selection.first !== null
            ? 'First corner set — click the opposite corner of the intersection.'
            : 'Click two opposite corners to draw the area around one intersection.'}
      </p>

      {selection.first !== null || selection.bbox !== null ? (
        <p>
          <button type="button" className="link-button" onClick={clear}>
            Clear selection
          </button>
        </p>
      ) : null}

      {tooLarge ? (
        <p className="warning" role="status">
          That box is {formatArea(areaKm2)} — over the 0.5 km² limit for one
          intersection. Pick a tighter area: creating stays disabled until the
          selection is 0.5 km² or smaller (the backend rejects larger areas too).
        </p>
      ) : null}
    </div>
  )
}
