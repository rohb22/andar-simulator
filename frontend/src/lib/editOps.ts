/**
 * Pure helpers for the network editor (Task 4.4).
 *
 * The editor holds ONE ordered ops list, sends it whole on Apply, and lets the
 * user remove any op. Everything that can silently be wrong about that list —
 * deduplication, removal, filtering, the human summary strings, and the local
 * sanity limits — lives here so it is unit-tested without React or a server.
 *
 * The five ops are the closed set of AGENTS.md §8 (docs/api.md `EditOp`); this
 * module never invents a sixth.
 */

import type {
  EditOp,
  JunctionType,
  NetworkGeometry,
} from '../api/types'

/** Limits copied from the contract (`SetLaneCountOp` / `SetSpeedOp`). */
export const LANE_COUNT_MIN = 1
export const LANE_COUNT_MAX = 8
export const SPEED_KMH_MIN = 5
export const SPEED_KMH_MAX = 100

/** The only three editable junction types (`SetJunctionTypeOp.jtype`). */
export const JUNCTION_TYPES: readonly JunctionType[] = [
  'unregulated',
  'traffic_light',
  'priority',
]

/**
 * Plain-language names for the junction types. SUMO's internal name for
 * give-way control is `priority`; that word is not shown to the operator
 * because it is not what the junction does — either an officer or signal
 * controls it, or traffic gives way without one.
 */
export const JUNCTION_TYPE_LABELS: Readonly<Record<JunctionType, string>> = {
  unregulated: 'Unregulated — no signal or officer',
  traffic_light: 'Signalized — traffic lights',
  priority: 'Give-way rules — no signal (map default)',
}

/** A junction type as the operator reads it; unknown types stay verbatim. */
export function junctionTypeLabel(value: string): string {
  return isJunctionType(value) ? JUNCTION_TYPE_LABELS[value] : value
}

/** Runtime guard for a junction type read back from the API. */
export function isJunctionType(value: string): value is JunctionType {
  return (JUNCTION_TYPES as readonly string[]).includes(value)
}

// --- Canonical comparison ----------------------------------------------------

/** Stable JSON for an op, so key order never makes two equal ops look different. */
function canonical(value: unknown): string {
  if (value === null || typeof value !== 'object') return JSON.stringify(value)
  if (Array.isArray(value)) {
    return `[${value.map(canonical).join(',')}]`
  }
  const record = value as Record<string, unknown>
  const fields = Object.keys(record)
    .sort()
    .map((key) => `${JSON.stringify(key)}:${canonical(record[key])}`)
  return `{${fields.join(',')}}`
}

/** Two ops are identical when every field is (order-independent). */
export function sameOp(left: EditOp, right: EditOp): boolean {
  return canonical(left) === canonical(right)
}

/** The same ordered list, op for op — used to enable/disable Apply. */
export function opsEqual(
  left: readonly EditOp[],
  right: readonly EditOp[],
): boolean {
  if (left.length !== right.length) return false
  return left.every((op, index) => sameOp(op, right[index]))
}

// --- List operations (all pure: they return a new array) ---------------------

/**
 * Append `op`, unless an identical op is already staged. A duplicate is
 * dropped because re-applying it would change nothing and only clutter the
 * visible list; the return value is always a fresh array for React state.
 */
export function addOp(list: readonly EditOp[], op: EditOp): EditOp[] {
  if (list.some((existing) => sameOp(existing, op))) return [...list]
  return [...list, op]
}

/** Remove the op at `index`; an out-of-range index returns a copy unchanged. */
export function removeOp(list: readonly EditOp[], index: number): EditOp[] {
  if (!Number.isInteger(index) || index < 0 || index >= list.length) {
    return [...list]
  }
  return list.filter((_, position) => position !== index)
}

/** The staged edge ops (`set_lane_count`/`set_speed`/`toggle_one_way`) for one edge. */
export function opsForEdge(
  list: readonly EditOp[],
  edgeId: string,
): EditOp[] {
  return list.filter((op) => 'edge_id' in op && op.edge_id === edgeId)
}

// --- Human summaries ---------------------------------------------------------

/** `40` but `40.5` — no trailing `.0` for whole speeds. */
function formatNumber(value: number): string {
  if (!Number.isFinite(value)) return String(value)
  if (Number.isInteger(value)) return String(value)
  return String(Number(value.toFixed(2)))
}

/** One plain-language line for the ops panel, in the list's own order. */
export function summarizeOp(op: EditOp): string {
  switch (op.op) {
    case 'set_lane_count': {
      const lanes = op.count === 1 ? 'lane' : 'lanes'
      return `edge ${op.edge_id} → ${op.count} ${lanes}`
    }
    case 'set_speed':
      return `edge ${op.edge_id} → ${formatNumber(op.speed_kmh)} km/h`
    case 'toggle_one_way':
      return `edge ${op.edge_id} → toggle one-way`
    case 'set_turn_permission':
      return op.allowed
        ? `re-allow ${op.from_edge} → ${op.to_edge}`
        : `ban ${op.from_edge} → ${op.to_edge}`
    case 'set_junction_type':
      return `junction ${op.junction_id} → ${junctionTypeLabel(op.jtype)}`
    default:
      return 'unknown edit op'
  }
}

export function summarizeOps(list: readonly EditOp[]): string[] {
  return list.map(summarizeOp)
}

// --- Local sanity check ------------------------------------------------------

/** The network ids a ban has to resolve against. */
export interface OpContext {
  edgeIds: ReadonlySet<string>
  junctionIds: ReadonlySet<string>
}

export function opContext(network: NetworkGeometry): OpContext {
  return {
    edgeIds: new Set(network.edges.map((edge) => edge.id)),
    junctionIds: new Set(network.junctions.map((junction) => junction.id)),
  }
}

/**
 * Catch the mistakes the controls can still produce (a typed 9 or 200, a turn
 * naming an edge the network does not have) before a round trip. Returns one
 * plain sentence per problem; `[]` means "send it and let the backend decide".
 *
 * Deliberately NOT checked here: whether an edge op still resolves against the
 * CURRENT network. The stored list is applied to the untouched OSM base in
 * order, so an edge created/removed by an earlier op is legitimate — only the
 * turn ban's two ids must exist in the network the user is looking at.
 */
export function validateOpsLocally(
  ops: readonly EditOp[],
  context: OpContext,
): string[] {
  const messages: string[] = []

  for (const op of ops) {
    switch (op.op) {
      case 'set_lane_count':
        if (!Number.isInteger(op.count)) {
          messages.push(
            `edge ${op.edge_id}: lane count must be a whole number ${LANE_COUNT_MIN}..${LANE_COUNT_MAX} (got ${op.count})`,
          )
        } else if (op.count < LANE_COUNT_MIN || op.count > LANE_COUNT_MAX) {
          messages.push(
            `edge ${op.edge_id}: lane count must be ${LANE_COUNT_MIN}..${LANE_COUNT_MAX} (got ${op.count})`,
          )
        }
        break
      case 'set_speed':
        if (!Number.isFinite(op.speed_kmh)) {
          messages.push(
            `edge ${op.edge_id}: speed must be a number ${SPEED_KMH_MIN}..${SPEED_KMH_MAX} km/h`,
          )
        } else if (
          op.speed_kmh < SPEED_KMH_MIN ||
          op.speed_kmh > SPEED_KMH_MAX
        ) {
          messages.push(
            `edge ${op.edge_id}: speed ${formatNumber(op.speed_kmh)} km/h is outside ${SPEED_KMH_MIN}..${SPEED_KMH_MAX}`,
          )
        }
        break
      case 'toggle_one_way':
        break
      case 'set_turn_permission': {
        const ends: Array<[string, string]> = [
          ['from', op.from_edge],
          ['to', op.to_edge],
        ]
        for (const [role, edgeId] of ends) {
          if (!context.edgeIds.has(edgeId)) {
            messages.push(
              `turn ban ${op.from_edge} → ${op.to_edge}: ${role} edge ${edgeId} is not in the network`,
            )
          }
        }
        break
      }
      case 'set_junction_type':
        if (!isJunctionType(op.jtype)) {
          messages.push(
            `junction ${op.junction_id}: type "${op.jtype}" is not unregulated, signalized or give-way rules`,
          )
        }
        break
      default: {
        // Only reachable from a hand-edited state file; never guess.
        const unknown = (op as { op?: unknown }).op
        messages.push(`unknown edit op ${String(unknown)}`)
      }
    }
  }

  return messages
}
