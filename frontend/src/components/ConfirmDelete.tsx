/**
 * Two-step delete, shared by the project list and the project page
 * (docs/tasks/addendum-delete-project.md, Task A.2).
 *
 * Nothing irreversible happens on the first click: the red action expands to an
 * inline confirmation naming the project and exactly what disappears, with
 * **Delete permanently** and **Cancel**. A `204` from `DELETE /projects/{id}`
 * is the caller's cue (refresh the list, or leave the page); every failure —
 * including the backend's `409 JOB_RUNNING` — stays visible here and its
 * message is rendered verbatim (AGENTS.md §14: no rewritten errors).
 */

import { useState } from 'react'

import { deleteProject } from '../api/client'
import ErrorNote from './ErrorNote'

interface ConfirmDeleteProps {
  projectId: string
  projectName: string
  /** Called only after the backend confirmed the delete (`204`). */
  onDeleted: () => void
  /** Text of the initial red action; the project page uses "Delete project". */
  label?: string
}

export default function ConfirmDelete({
  projectId,
  projectName,
  onDeleted,
  label = 'Delete project',
}: ConfirmDeleteProps) {
  const [confirming, setConfirming] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [error, setError] = useState<unknown>(null)

  async function deletePermanently() {
    if (deleting) return

    setDeleting(true)
    setError(null)
    try {
      await deleteProject(projectId)
      setConfirming(false)
      onDeleted()
    } catch (cause) {
      setError(cause)
    } finally {
      setDeleting(false)
    }
  }

  if (!confirming) {
    return (
      <button
        type="button"
        className="button-danger"
        onClick={() => {
          setError(null)
          setConfirming(true)
        }}
      >
        {label}
      </button>
    )
  }

  return (
    <div
      className="confirm-delete"
      role="group"
      aria-label={`Confirm deleting ${projectName}`}
    >
      <p>
        Delete <strong>{projectName}</strong>? This removes its network, demand,
        results and plans on disk. This cannot be undone.
      </p>
      <div className="confirm-delete-actions">
        <button
          type="button"
          className="button-danger"
          onClick={deletePermanently}
          disabled={deleting}
        >
          {deleting ? 'Deleting…' : 'Delete permanently'}
        </button>
        <button
          type="button"
          onClick={() => setConfirming(false)}
          disabled={deleting}
        >
          Cancel
        </button>
      </div>
      <ErrorNote error={error} title="Could not delete the project" />
    </div>
  )
}
