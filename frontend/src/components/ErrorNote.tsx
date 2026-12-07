/**
 * One error box shared by the list/create/project pages. It renders the API's
 * message and every `details` line VERBATIM (AGENTS.md §7/§14: no silent
 * fallbacks, no reworded errors). Non-`ApiError` failures (e.g. a missing
 * `VITE_API_URL`) still show their own message.
 */

import { ApiError } from '../api/client'

interface ErrorNoteProps {
  error: unknown
  /** Optional short heading, e.g. "Backend unreachable". */
  title?: string
}

function messageOf(error: unknown): string {
  if (error instanceof Error) return error.message
  return String(error)
}

function detailsOf(error: unknown): string[] {
  return error instanceof ApiError ? error.details : []
}

export default function ErrorNote({ error, title }: ErrorNoteProps) {
  if (error === null || error === undefined) return null

  const details = detailsOf(error)

  return (
    <div className="error-note" role="alert">
      {title ? (
        <p>
          <strong>{title}</strong>
        </p>
      ) : null}
      <p>{messageOf(error)}</p>
      {details.length > 0 ? (
        <ul>
          {details.map((line, index) => (
            <li key={`${index}:${line}`}>
              <code>{line}</code>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  )
}
