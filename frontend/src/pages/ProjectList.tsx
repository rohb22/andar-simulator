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
    <section className="projects-page">
      <div className="page-heading page-heading-hero">
        <div>
          <span className="eyebrow">Your workspace</span>
          <h1>Intersection projects</h1>
          <p className="page-intro">
            Review traffic, test improvements, and create a practical plan for
            one intersection at a time.
          </p>
        </div>
        <Link className="button-link" to="/new">
          + Start a new project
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
        <div className="empty-state">
          <div className="empty-state-icon" aria-hidden="true">＋</div>
          <h2>Start with your first intersection</h2>
          <p>Choose a small area on the map, then add traffic counts when you’re ready.</p>
          <Link className="button-link" to="/new">Create your first project</Link>
        </div>
      ) : null}

      {projects !== null && projects.length > 0 ? (
        <ul className="card-list">
          {projects.map((project) => (
            <li key={project.id} className="card project-card">
              <div className="project-card-main">
                <span className="status-badge">{project.status}</span>
                <h2>
                  <Link to={`/p/${encodeURIComponent(project.id)}?tab=network`}>
                    {project.name}
                  </Link>
                </h2>
                <p className="muted">Created {createdLabel(project.created_at)}</p>
                <Link className="text-link" to={`/p/${encodeURIComponent(project.id)}?tab=network`}>
                  Continue project →
                </Link>
              </div>
              <div className="card-actions">
                <ConfirmDelete
                  projectId={project.id}
                  projectName={project.name}
                  label="Delete project"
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
