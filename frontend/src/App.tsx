/**
 * App shell and routes (Task 4.2, demo fallback Task 4.8):
 *
 *   live:    /            ProjectList
 *            /new         ProjectCreate
 *            /p/:id       ProjectPage — four tabs (?tab=network|demand|run|plans)
 *   offline: /            DemoList — read-only /demo/index.json projects
 *            /new, /p/*   DemoBlocked (needs the backend)
 *   always:  /demo/:slug  one read-only demo project
 *            *            not found
 *
 * A `/health` probe with a 3 s deadline (Task 4.8) decides live vs. offline.
 * Offline shows the global "Backend offline — demo mode (read-only)" banner
 * with a retry button; the UI never goes blank (AGENTS.md §11). No page
 * recomputes API results client-side, and every screen carries the
 * "simulated estimates" reminder (AGENTS.md §9/§10).
 */

import { useEffect, useState } from 'react'
import {
  BrowserRouter,
  Link,
  NavLink,
  Route,
  Routes,
  useLocation,
  useNavigate,
  useParams,
  useSearchParams,
} from 'react-router-dom'

import { getProject, switchJunction } from './api/client'
import type { JunctionCandidate, Project } from './api/types'
import ConfirmDelete from './components/ConfirmDelete'
import ErrorNote from './components/ErrorNote'
import { DemoProvider, useDemoMode } from './demo/DemoProvider'
import { READ_ONLY_BANNER } from './lib/demoMode'
import DemoList, { DemoBlocked, DemoProjectPage } from './pages/DemoList'
import DemandPage from './pages/DemandPage'
import NetworkPage from './pages/NetworkPage'
import PlansPage from './pages/PlansPage'
import ProjectCreate from './pages/ProjectCreate'
import ProjectList from './pages/ProjectList'
import RunPage from './pages/RunPage'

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

function ProjectPage() {
  const { id } = useParams()
  const projectId = id ?? ''
  const location = useLocation()
  const navigate = useNavigate()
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

      {project !== null ? (
        <div className="page-actions">
          <ConfirmDelete
            projectId={project.id}
            projectName={project.name}
            label="Delete project"
            onDeleted={() => navigate('/')}
          />
        </div>
      ) : null}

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

      {activeTab === 'network' ? (
        <NetworkPage
          projectId={projectId}
          targetJunctionId={project?.junction_id ?? null}
        />
      ) : null}
      {activeTab === 'demand' ? <DemandPage projectId={projectId} /> : null}
      {activeTab === 'run' ? <RunPage projectId={projectId} /> : null}
      {activeTab === 'plans' ? <PlansPage projectId={projectId} /> : null}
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

/** Task 4.8: visible while the initial `/health` probe is in flight. */
function CheckingBackend() {
  const { apiUrl } = useDemoMode()

  return (
    <section>
      <h1>Checking the backend…</h1>
      <p className="muted">
        Waiting up to 3 seconds for <code>{apiUrl}/health</code>. If it does not
        answer, the app switches to read-only demo mode — it never shows a blank
        screen.
      </p>
    </section>
  )
}

/** The global offline banner: honest state, one retry, always on screen. */
function OfflineBanner() {
  const { lastError, retry, retrying, apiUrl } = useDemoMode()
  const detail =
    lastError instanceof Error ? lastError.message : String(lastError ?? '')

  return (
    <div className="demo-banner" role="alert">
      <div className="demo-banner-text">
        <strong>{READ_ONLY_BANNER}</strong>{' '}
        Every screen below is static demo data; nothing can be created, edited or
        simulated until the backend answers. Backend: <code>{apiUrl}</code>.
        {detail !== '' ? <span className="muted"> {detail}</span> : null}
      </div>
      <button type="button" onClick={retry} disabled={retrying}>
        {retrying ? 'Checking…' : 'Retry connection'}
      </button>
    </div>
  )
}

function AppShell() {
  const { state, online } = useDemoMode()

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

      {state === 'offline' ? <OfflineBanner /> : null}

      {state === 'checking' ? (
        <Routes>
          <Route path="/demo/:slug" element={<DemoProjectPage />} />
          <Route path="*" element={<CheckingBackend />} />
        </Routes>
      ) : online ? (
        <Routes>
          <Route path="/" element={<ProjectList />} />
          <Route path="/new" element={<ProjectCreate />} />
          <Route path="/p/:id" element={<ProjectPage />} />
          <Route path="/demo/:slug" element={<DemoProjectPage />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      ) : (
        <Routes>
          <Route path="/" element={<DemoList />} />
          <Route
            path="/new"
            element={<DemoBlocked action="create a project" />}
          />
          <Route
            path="/p/:id"
            element={<DemoBlocked action="open a live project" />}
          />
          <Route path="/demo/:slug" element={<DemoProjectPage />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      )}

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
      <DemoProvider>
        <AppShell />
      </DemoProvider>
    </BrowserRouter>
  )
}
