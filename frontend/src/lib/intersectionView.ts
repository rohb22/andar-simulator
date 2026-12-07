/**
 * Pure view/edit logic for the intersection curation canvas (Task C.4). No
 * React, no fetch: how the touching edges become named street pairs, how the
 * per-street controls map onto entering/exiting/excluded edge roles, and the
 * full POST payload all live here so they are unit-tested.
 *
 * The curation contract (docs/api.md): the centre is one or more junction ids;
 * every edge touching it is entering (to-junction in the centre) or exiting
 * (from-junction in the centre); an edge between centre nodes is internal and
 * never an arm. The editor presents one row per street **pair** (`X` / `-X`),
 * because a two-way street is two edges but one street to the person using it.
 */

import type {
  IntersectionDoc,
  IntersectionEdge,
  IntersectionRole,
} from '../api/types'

/** The four choices one street row offers. */
export type ArmMode = 'two-way' | 'entering' | 'exiting' | 'excluded'

/** The minimum an edge needs to be grouped; `network.edges` satisfies it. */
export interface TouchingEdge {
  id: string
  from_junction: string
  to_junction: string
}

/** One street pair: its edges, direction split, name and displayed mode. */
export interface ArmGroup {
  /** The pair key: the positive edge id (`X` for `X`/`-X`). */
  pair: string
  /** Every edge of the pair touching the centre (entering then exiting). */
  ids: string[]
  /** The pair's entering-geometry edge ids. */
  entering: string[]
  /** The pair's exiting-geometry edge ids. */
  exiting: string[]
  /** The first non-null curation name, or null. */
  name: string | null
  /** What the row currently says: two-way / entering only / exiting only / excluded. */
  mode: ArmMode
  /** The role every id has in the current document (defaults included). */
  roles: Record<string, IntersectionRole>
}

/** Direction text for a street row (docs/tasks/addendum-curation.md C.4). */
export const ARM_MODE_ARROWS: Readonly<Record<ArmMode, string>> = {
  'two-way': '⇄',
  entering: '→',
  exiting: '←',
  excluded: '—',
}

/** Labels for the role select. */
export const ARM_MODE_LABELS: Readonly<Record<ArmMode, string>> = {
  'two-way': 'Two-way',
  entering: 'Entering only',
  exiting: 'Exiting only',
  excluded: 'Excluded',
}

/** `-201` → `201`; ids without the reverse prefix are their own pair key. */
export function pairKey(edgeId: string): string {
  return edgeId.startsWith('-') ? edgeId.slice(1) : edgeId
}

/** Toggle one junction id in/out of the centre, preserving click order. */
export function toggleCenter(
  centerJunctionIds: ReadonlyArray<string>,
  junctionId: string,
): string[] {
  return centerJunctionIds.includes(junctionId)
    ? centerJunctionIds.filter((id) => id !== junctionId)
    : [...centerJunctionIds, junctionId]
}

/**
 * The backend's own "largest junction" rule (Task C.1): the junction with the
 * most incoming real edges, id breaking ties. Used by the no-selection shortcut.
 */
export function largestJunction(
  edges: ReadonlyArray<TouchingEdge>,
): string | null {
  const incoming = new Map<string, number>()
  for (const edge of edges) {
    incoming.set(edge.to_junction, (incoming.get(edge.to_junction) ?? 0) + 1)
  }

  let best: { count: number; id: string } | null = null
  for (const [id, count] of incoming) {
    if (
      best === null ||
      count > best.count ||
      (count === best.count && id < best.id)
    ) {
      best = { count, id }
    }
  }
  return best?.id ?? null
}

/** The stored role when it agrees with the geometry, else the geometry's role. */
function roleFor(
  stored: IntersectionEdge | undefined,
  direction: IntersectionRole,
): IntersectionRole {
  if (stored?.role === 'excluded') return 'excluded'
  return direction
}

function modeOf(
  entering: ReadonlyArray<string>,
  exiting: ReadonlyArray<string>,
  roles: Record<string, IntersectionRole>,
): ArmMode {
  const keptEntering = entering.some((id) => roles[id] === 'entering')
  const keptExiting = exiting.some((id) => roles[id] === 'exiting')
  if (keptEntering && keptExiting) return 'two-way'
  if (keptEntering) return 'entering'
  if (keptExiting) return 'exiting'
  return 'excluded'
}

/**
 * Group every real edge touching the centre into street pairs.
 *
 * Internal edges (both endpoints in the centre) are returned separately so the
 * panel can hide them behind one plain note. Missing document entries default
 * to the geometry's direction — the same default the backend proposes — so a
 * centre picked in the map always opens with a complete, savable roster.
 */
export function buildArmGroups(
  edges: ReadonlyArray<TouchingEdge & { name?: string; label?: string }>,
  document: IntersectionDoc,
  centerJunctionIds: ReadonlyArray<string>,
): { groups: ArmGroup[]; internal: string[] } {
  const centre = new Set(centerJunctionIds)
  const internal: string[] = []
  const byPair = new Map<string, ArmGroup>()

  for (const edge of edges) {
    const fromIn = centre.has(edge.from_junction)
    const toIn = centre.has(edge.to_junction)
    if (!fromIn && !toIn) continue
    if (fromIn && toIn) {
      internal.push(edge.id)
      continue
    }

    const direction: IntersectionRole = toIn ? 'entering' : 'exiting'
    const stored = document.edges[edge.id]
    const role = roleFor(stored, direction)
    const key = pairKey(edge.id)
    let group = byPair.get(key)
    if (group === undefined) {
      group = {
        pair: key,
        ids: [],
        entering: [],
        exiting: [],
        name: null,
        mode: 'excluded',
        roles: {},
      }
      byPair.set(key, group)
    }

    if (!group.ids.includes(edge.id)) {
      group.ids.push(edge.id)
      if (direction === 'entering') group.entering.push(edge.id)
      else group.exiting.push(edge.id)
    }
    group.roles[edge.id] = role
    if (group.name === null && stored?.name !== null && stored?.name !== undefined) {
      group.name = stored.name
    }
  }

  const groups = [...byPair.values()]
    .sort((left, right) => left.pair.localeCompare(right.pair))
    .map((group) => ({
      ...group,
      mode: modeOf(group.entering, group.exiting, group.roles),
    }))

  return { groups, internal }
}

/**
 * Apply a street-row mode to the document: two-way keeps both directions;
 * entering only excludes the outgoing edges; exiting only excludes the incoming
 * edges; excluded excludes both. Returns a copy (roles only, names untouched).
 */
export function setArmMode(
  document: IntersectionDoc,
  group: ArmGroup,
  mode: ArmMode,
): IntersectionDoc {
  const edges = { ...document.edges }
  const assign = (edgeId: string, role: IntersectionRole) => {
    edges[edgeId] = { name: edges[edgeId]?.name ?? null, role }
  }

  for (const edgeId of group.entering) {
    assign(
      edgeId,
      mode === 'two-way' || mode === 'entering' ? 'entering' : 'excluded',
    )
  }
  for (const edgeId of group.exiting) {
    assign(
      edgeId,
      mode === 'two-way' || mode === 'exiting' ? 'exiting' : 'excluded',
    )
  }

  return { ...document, edges }
}

/**
 * Set one street name on every edge of the pair. A blank or whitespace-only
 * name becomes null (the backend's "unnamed" value), never an empty string.
 */
export function setArmName(
  document: IntersectionDoc,
  group: ArmGroup,
  name: string,
): IntersectionDoc {
  const cleaned = name.trim() === '' ? null : name
  const edges = { ...document.edges }
  for (const edgeId of group.ids) {
    edges[edgeId] = {
      name: cleaned,
      role: edges[edgeId]?.role ?? group.roles[edgeId] ?? 'excluded',
    }
  }
  return { ...document, edges }
}

/**
 * The full `POST /projects/{id}/intersection` body: every touching edge's role,
 * and `phase_order` = the kept entering edges in the rows' displayed order.
 */
export function savePayload(
  centerJunctionIds: ReadonlyArray<string>,
  groups: ReadonlyArray<ArmGroup>,
): IntersectionDoc {
  const edges: Record<string, IntersectionEdge> = {}
  const phaseOrder: string[] = []

  for (const group of groups) {
    const name =
      group.name === null || group.name.trim() === '' ? null : group.name
    for (const edgeId of group.ids) {
      const role = group.roles[edgeId] ?? 'excluded'
      edges[edgeId] = { name, role }
      if (role === 'entering' && group.entering.includes(edgeId)) {
        phaseOrder.push(edgeId)
      }
    }
  }

  return {
    center_junctions: [...centerJunctionIds],
    edges,
    phase_order: phaseOrder,
  }
}
