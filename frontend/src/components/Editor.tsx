/**
 * The network editor (Task 4.4) — exactly the five edit types of AGENTS.md §8
 * and no sixth:
 *
 *   1. lane count per edge           (`set_lane_count`, 1..8)
 *   2. speed limit per edge          (`set_speed`, 5..100 km/h)
 *   3. one-way toggle per edge       (`toggle_one_way`)
 *   4. turn ban                      (`set_turn_permission`, `allowed: false`)
 *   5. junction type                 (`set_junction_type`, 3 allowed values)
 *
 * The page keeps ONE ordered ops list. Controls only STAGE ops into it; the
 * list is shown in full, each op is removable, and `Apply` sends the whole
 * list (`POST /network/edits` is a full list, never a delta — docs/api.md).
 * The backend then rebuilds from the untouched OSM base, so removing an op
 * and applying again is the only way to un-ban a turn (an `allowed: true` op
 * is a documented no-op — the rule from Phase 3).
 *
 * Response handling follows the contract literally: a `200` shows the new
 * `network_version` and every `notes` line and asks NetworkPage to re-fetch;
 * a `valid: false` body renders every `EditFailure` VERBATIM in red and the
 * local list is left exactly as it was (nothing was persisted).
 */

import { useEffect, useMemo, useState, type FormEvent } from 'react'

import {
  ApiError,
  applyEdits,
  getEdits,
  parseEditFailures,
} from '../api/client'
import type {
  EditFailure,
  EditOp,
  Edge,
  Junction,
  JunctionType,
  NetworkGeometry,
  Turn,
} from '../api/types'
import {
  JUNCTION_TYPES,
  LANE_COUNT_MAX,
  LANE_COUNT_MIN,
  SPEED_KMH_MAX,
  SPEED_KMH_MIN,
  addOp,
  isJunctionType,
  opContext,
  opsEqual,
  opsForEdge,
  removeOp,
  summarizeOp,
  summarizeOps,
  validateOpsLocally,
} from '../lib/editOps'
import ErrorNote from './ErrorNote'

interface EditorProps {
  projectId: string
  network: NetworkGeometry
  /** Selected by a click on the map (lifted to NetworkPage). */
  selectedEdgeId: string | null
  selectedJunctionId: string | null
  /** Asks NetworkPage to re-fetch `GET /network` after a successful Apply. */
  onNetworkUpdated: () => void
}

interface AppliedOutcome {
  version: number
  notes: string[]
}

/**
 * The contract's `speed_kmh` as input text, rounded to 2 decimals for DISPLAY
 * only. `netconvert` writes full floats (e.g. `50.00400161743164`); showing
 * them raw is ugly and, with a whole-number `step`, the browser marks the
 * untouched prefill invalid. Rounding is presentation-only — the staged op
 * carries whatever the user leaves in the field and the backend owns the
 * real 5..100 limit.
 */
function speedText(speedKmh: number): string {
  const rounded = Math.round(speedKmh * 100) / 100
  return String(rounded)
}

// --- Edge panel: lane count, speed, one-way ----------------------------------

interface EdgePanelProps {
  edge: Edge
  staged: EditOp[]
  onStage: (op: EditOp) => void
}

function EdgePanel({ edge, staged, onStage }: EdgePanelProps) {
  const [laneCount, setLaneCount] = useState(String(edge.lane_count))
  const [speed, setSpeed] = useState(speedText(edge.speed_kmh))

  function stageLaneCount(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (laneCount.trim() === '') return
    const count = Number(laneCount)
    if (!Number.isFinite(count)) return
    onStage({ op: 'set_lane_count', edge_id: edge.id, count })
  }

  function stageSpeed(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (speed.trim() === '') return
    const speedKmh = Number(speed)
    if (!Number.isFinite(speedKmh)) return
    onStage({ op: 'set_speed', edge_id: edge.id, speed_kmh: speedKmh })
  }

  const stagedLines = summarizeOps(staged)

  return (
    <div className="editor-panel">
      <h3>
        Edge <code>{edge.id}</code>
      </h3>
      <p className="muted">
        {edge.name.trim() === '' ? '(unnamed edge)' : edge.name} · currently{' '}
        {edge.lane_count} lane{edge.lane_count === 1 ? '' : 's'} ·{' '}
        {speedText(edge.speed_kmh)} km/h · {edge.one_way ? 'one-way' : 'two-way'}
      </p>

      <form className="editor-field" onSubmit={stageLaneCount}>
        <label htmlFor={`lane-count-${edge.id}`}>
          Lane count ({LANE_COUNT_MIN}..{LANE_COUNT_MAX})
        </label>
        <input
          id={`lane-count-${edge.id}`}
          type="number"
          min={LANE_COUNT_MIN}
          max={LANE_COUNT_MAX}
          step={1}
          value={laneCount}
          onChange={(event) => setLaneCount(event.target.value)}
        />
        <button type="submit">Stage lane count</button>
      </form>

      <form className="editor-field" onSubmit={stageSpeed}>
        <label htmlFor={`speed-${edge.id}`}>
          Speed ({SPEED_KMH_MIN}..{SPEED_KMH_MAX} km/h)
        </label>
        <input
          id={`speed-${edge.id}`}
          type="number"
          min={SPEED_KMH_MIN}
          max={SPEED_KMH_MAX}
          step="any"
          value={speed}
          onChange={(event) => setSpeed(event.target.value)}
        />
        <button type="submit">Stage speed</button>
      </form>

      <div className="editor-field">
        <span>Direction</span>
        <button
          type="button"
          onClick={() => onStage({ op: 'toggle_one_way', edge_id: edge.id })}
        >
          Toggle one-way (currently {edge.one_way ? 'one-way' : 'two-way'})
        </button>
      </div>
      <p className="muted">
        The backend flips the street&rsquo;s direction pair and reports any
        mirrored edge in its notes.
      </p>

      {stagedLines.length > 0 ? (
        <p className="muted">
          Ops in this list for the edge: {stagedLines.join('; ')}
        </p>
      ) : null}
    </div>
  )
}

// --- Junction panel: type selector ------------------------------------------

interface JunctionPanelProps {
  junction: Junction
  onStage: (op: EditOp) => void
}

function JunctionPanel({ junction, onStage }: JunctionPanelProps) {
  const currentIsEditable = isJunctionType(junction.type)
  const [jtype, setJtype] = useState<JunctionType>(
    isJunctionType(junction.type) ? junction.type : 'priority',
  )

  function stageJunctionType(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    onStage({ op: 'set_junction_type', junction_id: junction.id, jtype })
  }

  return (
    <div className="editor-panel">
      <h3>
        Junction <code>{junction.id}</code>
      </h3>
      <p className="muted">
        Current type: <code>{junction.type}</code>
        {currentIsEditable ? '' : ' (not one of the three editable types)'}
      </p>

      <form className="editor-field" onSubmit={stageJunctionType}>
        <label htmlFor={`jtype-${junction.id}`}>Junction type</label>
        <select
          id={`jtype-${junction.id}`}
          value={jtype}
          onChange={(event) => setJtype(event.target.value as JunctionType)}
        >
          {JUNCTION_TYPES.map((type) => (
            <option key={type} value={type}>
              {type}
            </option>
          ))}
        </select>
        <button type="submit">Stage junction type</button>
      </form>
    </div>
  )
}

// --- Turn ban panel ----------------------------------------------------------

/** The labeled approaches of the target junction, in the API's turn order. */
function approachChoices(
  turns: ReadonlyArray<Turn>,
): Array<{ id: string; label: string }> {
  const seen = new Map<string, string>()
  for (const turn of turns) {
    if (!seen.has(turn.from_edge)) seen.set(turn.from_edge, turn.from_label)
  }
  return Array.from(seen, ([id, label]) => ({ id, label }))
}

interface TurnBanPanelProps {
  network: NetworkGeometry
  /** Pre-selects the clicked arm when it is one of the approaches. */
  selectedEdgeId: string | null
  onStage: (op: EditOp) => void
}

function TurnBanPanel({
  network,
  selectedEdgeId,
  onStage,
}: TurnBanPanelProps) {
  const approaches = useMemo(
    () => approachChoices(network.turns),
    [network.turns],
  )
  const initialFrom =
    selectedEdgeId !== null &&
    approaches.some((approach) => approach.id === selectedEdgeId)
      ? selectedEdgeId
      : (approaches[0]?.id ?? '')
  const [fromEdge, setFromEdge] = useState(initialFrom)
  const [toEdge, setToEdge] = useState(
    () =>
      network.turns.find((turn) => turn.from_edge === initialFrom)?.to_edge ??
      '',
  )

  const exits = network.turns.filter((turn) => turn.from_edge === fromEdge)

  function changeApproach(next: string) {
    setFromEdge(next)
    setToEdge(
      network.turns.find((turn) => turn.from_edge === next)?.to_edge ?? '',
    )
  }

  function stageBan(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (fromEdge === '' || toEdge === '') return
    onStage({
      op: 'set_turn_permission',
      from_edge: fromEdge,
      to_edge: toEdge,
      allowed: false,
    })
  }

  return (
    <div className="editor-panel">
      <h3>Turn ban</h3>
      {network.turns.length === 0 ? (
        <p className="muted">
          The network reports no turn movements at the target junction.
        </p>
      ) : (
        <form className="editor-field" onSubmit={stageBan}>
          <label htmlFor="ban-from">Approach edge</label>
          <select
            id="ban-from"
            value={fromEdge}
            onChange={(event) => changeApproach(event.target.value)}
          >
            {approaches.map((approach) => (
              <option key={approach.id} value={approach.id}>
                {approach.label} — {approach.id}
              </option>
            ))}
          </select>

          <label htmlFor="ban-to">Exit edge</label>
          <select
            id="ban-to"
            value={toEdge}
            onChange={(event) => setToEdge(event.target.value)}
          >
            {exits.map((turn, index) => (
              <option
                key={`${turn.to_edge}:${turn.turn}:${index}`}
                value={turn.to_edge}
              >
                {turn.to_label} — {turn.to_edge} (turn {turn.turn})
              </option>
            ))}
          </select>

          <button type="submit" disabled={toEdge === ''}>
            Ban this turn
          </button>
        </form>
      )}
      <p className="muted">
        To un-ban a turn, remove its op from the list below and Apply. The
        backend&rsquo;s <code>allowed: true</code> op is a documented no-op, so
        the editor never sends one.
      </p>
    </div>
  )
}

// --- Ops list ----------------------------------------------------------------

interface OpsPanelProps {
  ops: EditOp[]
  changed: boolean
  applying: boolean
  onRemove: (index: number) => void
  onApply: () => void
  onRestore: () => void
}

function OpsPanel({
  ops,
  changed,
  applying,
  onRemove,
  onApply,
  onRestore,
}: OpsPanelProps) {
  const restorePending = ops.length === 0 && changed

  return (
    <div className="editor-ops">
      <h3>
        Ops list ({ops.length} op{ops.length === 1 ? '' : 's'})
      </h3>
      <p className="muted">
        The backend rebuilds the network from the untouched OSM base and applies
        this list in order. Apply sends the full list, never a delta.
      </p>

      {ops.length === 0 ? (
        <p className="muted">No staged ops.</p>
      ) : (
        <ol className="ops-list">
          {ops.map((op, index) => (
            <li key={`${index}:${op.op}`} className="ops-item">
              <span>{summarizeOp(op)}</span>
              <button
                type="button"
                className="link-button"
                onClick={() => onRemove(index)}
                disabled={applying}
                aria-label={`Remove op ${index + 1}`}
              >
                Remove
              </button>
            </li>
          ))}
        </ol>
      )}

      <div className="editor-actions">
        <button
          type="button"
          onClick={onApply}
          disabled={applying || !changed}
        >
          {applying ? (
            <>
              <span className="spinner" aria-hidden="true" />
              Applying…
            </>
          ) : restorePending ? (
            'Apply 0 ops (restore OSM base)'
          ) : (
            `Apply ${ops.length} op${ops.length === 1 ? '' : 's'}`
          )}
        </button>
        <button
          type="button"
          onClick={onRestore}
          disabled={applying || (!changed && ops.length === 0)}
        >
          Restore OSM base
        </button>
        <span className="muted">
          {changed ? 'unapplied changes' : 'matches the stored ops list'}
        </span>
      </div>
      <p className="muted">
        Restore clears this list only; press Apply to send <code>ops: []</code>{' '}
        and rebuild from the untouched OSM base. The live network does not change
        until then.
      </p>
    </div>
  )
}

// --- Editor ------------------------------------------------------------------

export default function Editor({
  projectId,
  network,
  selectedEdgeId,
  selectedJunctionId,
  onNetworkUpdated,
}: EditorProps) {
  const [ops, setOps] = useState<EditOp[]>([])
  const [storedOps, setStoredOps] = useState<EditOp[]>([])
  const [loaded, setLoaded] = useState(false)
  const [loadError, setLoadError] = useState<unknown>(null)
  const [attempt, setAttempt] = useState(0)

  const [applying, setApplying] = useState(false)
  const [localIssues, setLocalIssues] = useState<string[]>([])
  const [failures, setFailures] = useState<EditFailure[]>([])
  const [applyError, setApplyError] = useState<unknown>(null)
  const [applied, setApplied] = useState<AppliedOutcome | null>(null)
  const [restoreHint, setRestoreHint] = useState(false)

  useEffect(() => {
    if (projectId === '') return
    let cancelled = false

    setLoaded(false)
    setLoadError(null)

    getEdits(projectId)
      .then((state) => {
        if (cancelled) return
        setOps(state.ops)
        setStoredOps(state.ops)
        setLoaded(true)
      })
      .catch((cause: unknown) => {
        if (!cancelled) setLoadError(cause)
      })

    return () => {
      cancelled = true
    }
  }, [projectId, attempt])

  const selectedEdge =
    selectedEdgeId === null
      ? null
      : (network.edges.find((edge) => edge.id === selectedEdgeId) ?? null)
  const selectedJunction =
    selectedJunctionId === null
      ? null
      : (network.junctions.find(
          (junction) => junction.id === selectedJunctionId,
        ) ?? null)

  const context = useMemo(() => opContext(network), [network])
  const changed = !opsEqual(ops, storedOps)

  // Any manual change means the previous outcome/errors are about an older list.
  function clearFeedback() {
    setLocalIssues([])
    setFailures([])
    setApplyError(null)
    setApplied(null)
    setRestoreHint(false)
  }

  function stage(op: EditOp) {
    setOps((list) => addOp(list, op))
    clearFeedback()
  }

  function removeAt(index: number) {
    setOps((list) => removeOp(list, index))
    clearFeedback()
  }

  function restoreBase() {
    setOps([])
    clearFeedback()
    setRestoreHint(true)
  }

  async function apply() {
    if (applying || !loaded) return

    const issues = validateOpsLocally(ops, context)
    setLocalIssues(issues)
    setFailures([])
    setApplyError(null)
    setApplied(null)
    setRestoreHint(false)
    if (issues.length > 0) return

    const sent = ops
    setApplying(true)
    try {
      const result = await applyEdits(projectId, sent)
      setStoredOps(sent)
      setApplied({ version: result.network_version, notes: result.notes })
      onNetworkUpdated()
    } catch (cause) {
      if (cause instanceof ApiError) {
        const rows = parseEditFailures(cause.body)
        if (rows.length > 0) {
          setFailures(rows)
        } else {
          setApplyError(cause)
        }
      } else {
        setApplyError(cause)
      }
    } finally {
      setApplying(false)
    }
  }

  return (
    <section className="card editor" aria-label="Network editor">
      <div className="page-heading">
        <h2>Editor</h2>
        <span className="status">
          {ops.length} staged op{ops.length === 1 ? '' : 's'}
        </span>
      </div>
      <p className="muted">
        Five edit types only: lane count, speed, one-way, turn ban, junction
        type. Controls stage ops into the list below; nothing touches the
        network until you press Apply.
      </p>

      {loadError !== null ? (
        <>
          <ErrorNote
            error={loadError}
            title="Could not load the stored ops list"
          />
          <button
            type="button"
            onClick={() => setAttempt((value) => value + 1)}
          >
            Retry loading ops
          </button>
        </>
      ) : null}
      {!loaded && loadError === null ? (
        <p className="muted">Loading stored ops…</p>
      ) : null}

      {selectedEdge === null && selectedJunction === null ? (
        <p className="muted">
          Click an arm (edge) or the junction on the map to select it for
          editing.
        </p>
      ) : null}

      <div className="editor-panels">
        {selectedEdge !== null ? (
          <EdgePanel
            // Reset the inputs whenever the refetched network changes a value.
            key={`edge:${selectedEdge.id}:${network.network_version}`}
            edge={selectedEdge}
            staged={opsForEdge(ops, selectedEdge.id)}
            onStage={stage}
          />
        ) : null}
        {selectedJunction !== null ? (
          <JunctionPanel
            key={`junction:${selectedJunction.id}:${network.network_version}`}
            junction={selectedJunction}
            onStage={stage}
          />
        ) : null}
        <TurnBanPanel
          key={`turns:${selectedEdgeId ?? ''}:${network.network_version}`}
          network={network}
          selectedEdgeId={selectedEdgeId}
          onStage={stage}
        />
      </div>

      <OpsPanel
        ops={ops}
        changed={changed}
        applying={applying}
        onRemove={removeAt}
        onApply={apply}
        onRestore={restoreBase}
      />

      {restoreHint ? (
        <p className="note" role="status">
          Ops list cleared. Press Apply to rebuild the network from the
          untouched OSM base (all applied edits are discarded).
        </p>
      ) : null}

      {localIssues.length > 0 ? (
        <div className="error-note" role="alert">
          <p>
            <strong>Local check — nothing was sent</strong>
          </p>
          <ul className="edit-failure-list">
            {localIssues.map((message, index) => (
              <li key={`${index}:${message}`}>{message}</li>
            ))}
          </ul>
        </div>
      ) : null}

      {failures.length > 0 ? (
        <div className="error-note" role="alert">
          <p>
            <strong>The backend rejected the ops list — network unchanged</strong>
          </p>
          <ul className="edit-failure-list">
            {failures.map((failure, index) => (
              <li key={`${index}:${failure.code}:${failure.message}`}>
                <code>[{failure.code}]</code> {failure.message}
                {failure.details.length > 0 ? (
                  <ul>
                    {failure.details.map((line, detailIndex) => (
                      <li key={`${detailIndex}:${line}`}>
                        <code>{line}</code>
                      </li>
                    ))}
                  </ul>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <ErrorNote error={applyError} title="Could not apply the ops list" />

      {applied !== null ? (
        <div className="note" role="status">
          <p>
            <strong>Applied — network version {applied.version}.</strong>
          </p>
          {applied.notes.length > 0 ? (
            <ul>
              {applied.notes.map((line, index) => (
                <li key={`${index}:${line}`}>{line}</li>
              ))}
            </ul>
          ) : (
            <p className="muted">The backend returned no notes.</p>
          )}
        </div>
      ) : null}
    </section>
  )
}
