import { useEffect, useMemo, useRef, useState } from 'react'

import type { AnimationResponse } from '../api/types'

const CANVAS_WIDTH = 900
const CANVAS_HEIGHT = 420
const PADDING = 28

/** Vehicle colours by SUMO vType id; unknown types stay neutral. */
const TYPE_COLORS: Readonly<Record<string, string>> = {
  car: '#2563eb',
  suv: '#1d4ed8',
  motorcycle: '#ea580c',
  jeepney: '#15803d',
  bus: '#7e22ce',
  truck: '#b91c1c',
  tricycle: '#0f766e',
  ebike: '#ca8a04',
}

/** Top-down vehicle footprints in metres, matching the backend vType table. */
const TYPE_SIZES: Readonly<
  Record<string, { length: number; width: number }>
> = {
  car: { length: 4.5, width: 1.8 },
  suv: { length: 4.8, width: 1.9 },
  jeepney: { length: 7.5, width: 2.0 },
  bus: { length: 12.0, width: 2.5 },
  truck: { length: 8.0, width: 2.4 },
  motorcycle: { length: 2.1, width: 0.8 },
  tricycle: { length: 2.6, width: 1.2 },
  ebike: { length: 2.0, width: 0.8 },
}

const DEFAULT_SIZE = { length: 4.5, width: 1.8 }

function roundRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  width: number,
  height: number,
  radius: number,
): void {
  const r = Math.min(radius, width / 2, height / 2)
  ctx.beginPath()
  ctx.moveTo(x + r, y)
  ctx.lineTo(x + width - r, y)
  ctx.quadraticCurveTo(x + width, y, x + width, y + r)
  ctx.lineTo(x + width, y + height - r)
  ctx.quadraticCurveTo(x + width, y + height, x + width - r, y + height)
  ctx.lineTo(x + r, y + height)
  ctx.quadraticCurveTo(x, y + height, x, y + height - r)
  ctx.lineTo(x, y + r)
  ctx.quadraticCurveTo(x, y, x + r, y)
  ctx.closePath()
}

/** Draw one recognizable top-down car/bus/truck instead of a dot. */
function drawVehicle(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  angleDeg: number,
  type: string,
  color: string,
  metresPerPixel: number,
): void {
  const size = TYPE_SIZES[type] ?? DEFAULT_SIZE
  const length = Math.max(14, size.length / metresPerPixel)
  const width = Math.max(6.5, size.width / metresPerPixel)
  // SUMO angle: 0° is north, 90° east. Canvas rotates from +x, so subtract 90.
  const angle = ((angleDeg - 90) * Math.PI) / 180

  ctx.save()
  ctx.translate(x, y)
  ctx.rotate(angle)

  ctx.fillStyle = color
  roundRect(ctx, -length / 2, -width / 2, length, width, width * 0.28)
  ctx.fill()
  ctx.strokeStyle = 'rgba(15, 23, 42, 0.35)'
  ctx.lineWidth = 1
  ctx.stroke()

  // Roof/windshield band: makes the rectangle read as a vehicle at a glance.
  ctx.fillStyle = 'rgba(255,255,255,0.72)'
  roundRect(
    ctx,
    -length * 0.12,
    -width * 0.34,
    length * 0.42,
    width * 0.68,
    width * 0.16,
  )
  ctx.fill()

  // Headlights at the front.
  ctx.fillStyle = 'rgba(255,255,255,0.95)'
  const light = Math.max(1.2, width * 0.13)
  ctx.fillRect(length / 2 - light, -width * 0.38, light, width * 0.2)
  ctx.fillRect(length / 2 - light, width * 0.18, light, width * 0.2)

  ctx.restore()
}

const SPEEDS = [4, 8, 16] as const

function clock(seconds: number): string {
  const total = Math.max(0, Math.round(seconds))
  const minutes = Math.floor(total / 60)
  const rest = String(total % 60).padStart(2, '0')
  return `${minutes}:${rest}`
}

interface SimulationPlayerProps {
  animation: AnimationResponse
  onClose: () => void
}

/**
 * Plays a recorded SUMO clip inside the app.
 *
 * The backend sends already-projected coordinates and downsampled frames, so
 * this component does no simulation work: it draws the roads once and one dot
 * per vehicle per frame on a canvas. That keeps playback smooth on a weak
 * enforcer laptop and avoids a second SUMO window.
 */
export default function SimulationPlayer({
  animation,
  onClose,
}: SimulationPlayerProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const [frameIndex, setFrameIndex] = useState(0)
  const [playing, setPlaying] = useState(true)
  const [speed, setSpeed] = useState<(typeof SPEEDS)[number]>(4)

  const lastIndex = Math.max(0, animation.frames.length - 1)
  const current = animation.frames[Math.min(frameIndex, lastIndex)]
  const typeColors = useMemo(
    () => animation.types.map((type) => TYPE_COLORS[type] ?? '#475569'),
    [animation.types],
  )

  useEffect(() => {
    if (!playing || animation.frames.length < 2) return
    const interval = Math.max(40, (animation.sample_s * 1000) / speed)
    const timer = window.setInterval(() => {
      setFrameIndex((index) => (index >= lastIndex ? 0 : index + 1))
    }, interval)
    return () => window.clearInterval(timer)
  }, [playing, speed, animation.sample_s, animation.frames.length, lastIndex])

  useEffect(() => {
    const canvas = canvasRef.current
    if (canvas === null || current === undefined) return

    const dpr = Math.max(1, window.devicePixelRatio || 1)
    if (canvas.width !== CANVAS_WIDTH * dpr) {
      canvas.width = CANVAS_WIDTH * dpr
      canvas.height = CANVAS_HEIGHT * dpr
    }
    const ctx = canvas.getContext('2d')
    if (ctx === null) return

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, CANVAS_WIDTH, CANVAS_HEIGHT)
    ctx.fillStyle = '#f8fafc'
    ctx.fillRect(0, 0, CANVAS_WIDTH, CANVAS_HEIGHT)

    const { minX, maxX, minY, maxY } = animation.bounds
    const spanX = Math.max(maxX - minX, 1e-6)
    const spanY = Math.max(maxY - minY, 1e-6)
    const scale = Math.min(
      (CANVAS_WIDTH - PADDING * 2) / spanX,
      (CANVAS_HEIGHT - PADDING * 2) / spanY,
    )
    const offsetX = (CANVAS_WIDTH - spanX * scale) / 2
    const offsetY = (CANVAS_HEIGHT - spanY * scale) / 2
    const project = (x: number, y: number): [number, number] => [
      offsetX + (x - minX) * scale,
      offsetY + (maxY - y) * scale,
    ]

    ctx.strokeStyle = '#64748b'
    ctx.lineWidth = 2.5
    ctx.lineCap = 'round'
    ctx.lineJoin = 'round'
    for (const edge of animation.edges) {
      if (edge.points.length < 2) continue
      ctx.beginPath()
      edge.points.forEach(([x, y], index) => {
        const [sx, sy] = project(x, y)
        if (index === 0) ctx.moveTo(sx, sy)
        else ctx.lineTo(sx, sy)
      })
      ctx.stroke()
    }

    const metresPerPixel = 1 / scale
    for (const [x, y, angle, typeIndex] of current.vehicles) {
      const [sx, sy] = project(x, y)
      const type = animation.types[typeIndex] ?? 'vehicle'
      drawVehicle(
        ctx,
        sx,
        sy,
        angle,
        type,
        typeColors[typeIndex] ?? '#475569',
        metresPerPixel,
      )
    }
  }, [animation, current, typeColors])

  return (
    <div className="animation-overlay" role="dialog" aria-modal="true" aria-label="Simulation playback">
      <section className="animation-panel">
        <header className="animation-header">
          <div>
            <span className="plan-time">{animation.window}</span>
            <h3>{animation.period_label} — simulation</h3>
          </div>
          <button type="button" className="link-button" onClick={onClose}>
            Close
          </button>
        </header>

        <canvas
          ref={canvasRef}
          className="animation-canvas"
          aria-label={`Recorded SUMO simulation for ${animation.period_label}`}
        />

        <div className="animation-controls">
          <button
            type="button"
            className="button-secondary"
            onClick={() => setPlaying((value) => !value)}
          >
            {playing ? 'Pause' : 'Play'}
          </button>
          <input
            type="range"
            min={0}
            max={lastIndex}
            value={Math.min(frameIndex, lastIndex)}
            onChange={(event) => {
              setPlaying(false)
              setFrameIndex(Number(event.target.value))
            }}
            aria-label="Simulation position"
          />
          <span className="animation-clock">
            {clock(current?.t ?? 0)} / {clock(animation.duration_s)}
          </span>
          <label className="animation-speed">
            Speed
            <select
              value={speed}
              onChange={(event) =>
                setSpeed(Number(event.target.value) as (typeof SPEEDS)[number])
              }
            >
              {SPEEDS.map((value) => (
                <option key={value} value={value}>
                  {value}×
                </option>
              ))}
            </select>
          </label>
        </div>

        <div className="animation-legend" aria-label="Vehicle classes">
          {animation.types.map((type, index) => (
            <span key={type}>
              <i style={{ backgroundColor: typeColors[index] }} aria-hidden="true" />
              {type}
            </span>
          ))}
        </div>
        <p className="muted animation-caption">
          Recorded after warm-up, first {clock(animation.duration_s)} of the
          simulated period. Vehicle shapes are drawn top-down and coloured by
          class.
        </p>
      </section>
    </div>
  )
}
