/**
 * `/` — every project, newest first (the API's order). When the backend cannot
 * be reached the page says so inline; the read-only demo fallback is Task 4.8
 * (AGENTS.md §11), not a silent empty list.
 */

import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { ApiError, listProjects } from '../api/client'
import type { Project } from '../api/types'
import ConfirmDelete from '../components/ConfirmDelete'
import ErrorNote from '../components/ErrorNote'

function createdLabel(createdAt: string): string {
  const date = new Date(createdAt)
  return Number.isNaN(date.getTime()) ? createdAt : date.toLocaleString()
}

export default function ProjectList() {
  const [projects, setProjects] = useState<Project[] | null>(null)
  const [error, setError] = useState<unknown>(null)
  // Bumped after a delete so the effect below re-reads the list (A.2).
  const [reloadToken, setReloadToken] = useState(0)

  useEffect(() => {
    let cancelled = false

    listProjects()
      .then((body) => {
        if (!cancelled) setProjects(body.projects)
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(cause)
      })

    return () => {
      cancelled = true
    }
  }, [reloadToken])

  const backendUnreachable = error instanceof ApiError && error.code === 'NETWORK'

  return (
    <section>
      <div className="page-heading">
        <h1>Projects</h1>
        <Link className="button-link" to="/new">
          New project
        </Link>
      </div>

      {backendUnreachable ? (
        <>
          <ErrorNote error={error} title="Backend unreachable" />
          <p className="muted">
            Demo mode (read-only project data) arrives in a later task. For now,
            start the backend and reload this page.
          </p>
        </>
      ) : null}

      {error !== null && !backendUnreachable ? (
        <ErrorNote error={error} title="Could not load projects" />
      ) : null}

      {projects === null && error === null ? (
        <p className="muted">Loading projects…</p>
      ) : null}

      {projects !== null && projects.length === 0 ? (
        <p>
          No projects yet. <Link to="/new">Create the first one</Link>.
        </p>
      ) : null}

      {projects !== null && projects.length > 0 ? (
        <ul className="card-list">
          {projects.map((project) => (
            <li key={project.id} className="card">
              <h2>
                <Link
                  to={`/p/${encodeURIComponent(project.id)}?tab=network`}
                >
                  {project.name}
                </Link>
              </h2>
              <p className="muted">
                <span className="status">{project.status}</span>
                {' · created '}
                {createdLabel(project.created_at)}
                {' · '}
                <code>{project.id}</code>
                {project.junction_id !== null ? (
                  <>
                    {' · junction '}
                    <code>{project.junction_id}</code>
                  </>
                ) : null}
              </p>
              <div className="card-actions">
                <ConfirmDelete
                  projectId={project.id}
                  projectName={project.name}
                  label="Delete"
                  onDeleted={() => setReloadToken((token) => token + 1)}
                />
              </div>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  )
}
