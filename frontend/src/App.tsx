/**
 * App shell and routes (Task 4.2):
 *
 *   /            ProjectList
 *   /new         ProjectCreate
 *   /p/:id       ProjectPage — four tab shells (?tab=network|demand|run|plans)
 *   *            not found
 *
 * The tab content is deliberately a labeled placeholder: Tasks 4.3–4.7 fill
 * each one. No page recomputes API results client-side, and every screen carries
 * the "simulated estimates" reminder (AGENTS.md §9/§10).
 */

import { useEffect, useState, type ReactNode } from 'react'
import {
  BrowserRouter,
  Link,
  NavLink,
  Route,
  Routes,
  useLocation,
  useParams,
  useSearchParams,
} from 'react-router-dom'

import { getProject, switchJunction } from './api/client'
import type { JunctionCandidate, Project } from './api/types'
import ErrorNote from './components/ErrorNote'
import ProjectCreate from './pages/ProjectCreate'
import ProjectList from './pages/ProjectList'

const TABS = [
  { id: 'network', label: 'Network' },
  { id: 'demand', label: 'Demand' },
  { id: 'run', label: 'Run & results' },
  { id: 'plans', label: 'Plans' },
] as const

type TabId = (typeof TABS)[number]['id']

function isTabId(value: string | null): value is TabId {
  return TABS.some((tab) => tab.id === value)
}

/** Router state handed over by a successful create (POST /projects 201). */
interface CreatedProjectState {
  project?: Project
  junctionCandidates?: JunctionCandidate[]
}

function formatCreatedAt(createdAt: string): string {
  const date = new Date(createdAt)
  return Number.isNaN(date.getTime()) ? createdAt : date.toLocaleString()
}

// --- Project page: header, junction candidates, tab shells -------------------

function TabPlaceholder({
  title,
  task,
  children,
}: {
  title: string
  task: string
  children: ReactNode
}) {
  return (
    <section className="card tab-panel" role="tabpanel" aria-label={title}>
      <h2>{title}</h2>
      <p className="muted">Placeholder — arrives in {task}.</p>
      {children}
    </section>
  )
}

function NetworkTab() {
  return (
    <TabPlaceholder title="Network" task="Tasks 4.3–4.4">
      <p>
        The network viewer (junction dots, edge polylines, N/E/S/W approach
        labels) and the five-operation editor will render here.
      </p>
    </TabPlaceholder>
  )
}

function DemandTab() {
  return (
    <TabPlaceholder title="Demand" task="Task 4.5">
      <p>
        Counts CSV upload, per-row validation errors and the visible
        &ldquo;assumed&rdquo; panel will render here.
      </p>
    </TabPlaceholder>
  )
}

function RunTab() {
  return (
    <TabPlaceholder title="Run & results" task="Task 4.6">
      <p>
        Simulate/optimize controls, live job progress, before/after metrics with
        seed variance, and the GEH validation badge will render here.
      </p>
    </TabPlaceholder>
  )
}

function PlansTab() {
  return (
    <TabPlaceholder title="Plans" task="Task 4.7">
      <p>
        The recommended signal timing or enforcer plan per period, plus the
        printable export, will render here.
      </p>
    </TabPlaceholder>
  )
}

function ProjectPage() {
  const { id } = useParams()
  const projectId = id ?? ''
  const location = useLocation()
  const [searchParams, setSearchParams] = useSearchParams()

  // Capture the create response once: tab clicks must not lose the candidate
  // list even if the router replaces the history entry.
  const [created] = useState<CreatedProjectState>(
    () => (location.state ?? {}) as CreatedProjectState,
  )

  const [project, setProject] = useState<Project | null>(created.project ?? null)
  const [candidates] = useState<JunctionCandidate[]>(
    created.junctionCandidates ?? [],
  )
  const [showCandidates, setShowCandidates] = useState(candidates.length > 0)
  const [switching, setSwitching] = useState<string | null>(null)
  const [switchNote, setSwitchNote] = useState<string | null>(null)
  const [switchError, setSwitchError] = useState<unknown>(null)
  const [loadError, setLoadError] = useState<unknown>(null)

  useEffect(() => {
    if (projectId === '') return
    let cancelled = false

    getProject(projectId)
      .then((body) => {
        if (!cancelled) setProject(body.project)
      })
      .catch((cause: unknown) => {
        if (!cancelled) setLoadError(cause)
      })

    return () => {
      cancelled = true
    }
  }, [projectId])

  async function switchToJunction(junctionId: string) {
    if (projectId === '' || switching !== null) return

    setSwitching(junctionId)
    setSwitchError(null)
    setSwitchNote(null)

    try {
      const result = await switchJunction(projectId, junctionId)
      setProject(result.project)
      // Verbatim: the backend explains when the switch cleared the demand.
      if (result.note !== undefined) setSwitchNote(result.note)
    } catch (cause) {
      setSwitchError(cause)
    } finally {
      setSwitching(null)
    }
  }

  const requestedTab = searchParams.get('tab')
  const activeTab: TabId = isTabId(requestedTab) ? requestedTab : 'network'

  return (
    <section>
      <p>
        <Link to="/">← All projects</Link>
      </p>

      <h1>{project?.name ?? 'Project'}</h1>

      {project !== null ? (
        <p className="muted">
          <span className="status">{project.status}</span>
          {' · '}
          <code>{project.id}</code>
          {' · '}
          {project.source === 'bbox' ? 'bbox import' : 'file upload'}
          {' · created '}
          {formatCreatedAt(project.created_at)}
          {project.junction_id !== null ? (
            <>
              {' · target junction '}
              <code>{project.junction_id}</code>
            </>
          ) : null}
        </p>
      ) : (
        <p className="muted">Loading project…</p>
      )}

      {loadError !== null ? (
        <ErrorNote error={loadError} title="Could not load the project" />
      ) : null}

      {showCandidates && candidates.length > 0 ? (
        <section className="card">
          <h2>Target junction</h2>
          <p>
            The backend auto-selected the junction with the most incoming edges.
            If this is the wrong crossing, switch it now — switching clears any
            demand uploaded for the previous junction.
          </p>
          <ul className="candidate-list">
            {candidates.map((candidate) => {
              const active = project?.junction_id === candidate.id
              return (
                <li
                  key={candidate.id}
                  className={active ? 'candidate active' : 'candidate'}
                >
                  <div>
                    <strong>{candidate.label}</strong>{' '}
                    <span className="muted">{candidate.id}</span>
                    <div className="muted">
                      {candidate.incoming_edges} incoming edges ·{' '}
                      {candidate.junction_type}
                    </div>
                  </div>
                  {active ? (
                    <span className="badge">active</span>
                  ) : (
                    <button
                      type="button"
                      onClick={() => switchToJunction(candidate.id)}
                      disabled={switching !== null}
                    >
                      {switching === candidate.id
                        ? 'Switching…'
                        : 'Use this junction'}
                    </button>
                  )}
                </li>
              )
            })}
          </ul>

          {switchNote !== null ? (
            <p className="note" role="status">
              {switchNote}
            </p>
          ) : null}

          <ErrorNote error={switchError} title="Could not switch junction" />

          <button
            type="button"
            className="link-button"
            onClick={() => setShowCandidates(false)}
          >
            Hide
          </button>
        </section>
      ) : null}

      <div className="tab-bar" role="tablist" aria-label="Project sections">
        {TABS.map((tab) => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={activeTab === tab.id}
            onClick={() => setSearchParams({ tab: tab.id })}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {activeTab === 'network' ? <NetworkTab /> : null}
      {activeTab === 'demand' ? <DemandTab /> : null}
      {activeTab === 'run' ? <RunTab /> : null}
      {activeTab === 'plans' ? <PlansTab /> : null}
    </section>
  )
}

// --- Shell -------------------------------------------------------------------

function NotFound() {
  return (
    <section>
      <h1>Page not found</h1>
      <p>
        <Link to="/">Back to projects</Link>
      </p>
    </section>
  )
}

function AppShell() {
  return (
    <main>
      <header className="app-nav">
        <Link className="brand" to="/">
          ANDAR Simulator
        </Link>
        <NavLink to="/" end>
          Projects
        </NavLink>
        <NavLink to="/new">New project</NavLink>
      </header>

      <Routes>
        <Route path="/" element={<ProjectList />} />
        <Route path="/new" element={<ProjectCreate />} />
        <Route path="/p/:id" element={<ProjectPage />} />
        <Route path="*" element={<NotFound />} />
      </Routes>

      <footer className="app-footer">
        <p>
          <strong>All results are simulated estimates — validate in the field.</strong>
        </p>
        <p>
          Vehicles follow SUMO&rsquo;s standard lane-based model; motorcycle
          filtering and lane sharing are not modeled. Demand is one typical day
          per time-of-day period (no day-of-week or holiday logic).
        </p>
      </footer>
    </main>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <AppShell />
    </BrowserRouter>
  )
}
