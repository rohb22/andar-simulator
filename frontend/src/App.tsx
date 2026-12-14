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
  Route,
  Routes,
  useLocation,
  useNavigate,
  useParams,
  useSearchParams,
} from 'react-router-dom'

import { getProject } from './api/client'
import type { Project } from './api/types'
import { AppFooter, AppNav } from './components/AppChrome'
import ConfirmDelete from './components/ConfirmDelete'
import ErrorNote from './components/ErrorNote'
import { DemoProvider, useDemoMode } from './demo/DemoProvider'
import DemoList, { DemoBlocked, DemoProjectPage } from './pages/DemoList'
import DemandPage from './pages/DemandPage'
import HelpPage from './pages/HelpPage'
import NetworkPage from './pages/NetworkPage'
import PlansPage from './pages/PlansPage'
import ProjectCreate from './pages/ProjectCreate'
import ProjectList from './pages/ProjectList'
import RunPage from './pages/RunPage'

const TABS = [
  { id: 'network', label: 'Review intersection', step: '1' },
  { id: 'demand', label: 'Add traffic counts', step: '2' },
  { id: 'run', label: 'Run analysis', step: '3' },
  { id: 'plans', label: 'View plan', step: '4' },
] as const

type TabId = (typeof TABS)[number]['id']

function isTabId(value: string | null): value is TabId {
  return TABS.some((tab) => tab.id === value)
}

function formatCreatedAt(createdAt: string): string {
  const date = new Date(createdAt)
  return Number.isNaN(date.getTime()) ? createdAt : date.toLocaleString()
}

// --- Project page: header and tab shells ------------------------------------

function ProjectPage() {
  const { id } = useParams()
  const projectId = id ?? ''
  const location = useLocation()
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()

  const [project, setProject] = useState<Project | null>(
    () => ((location.state ?? {}) as { project?: Project }).project ?? null,
  )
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

  const requestedTab = searchParams.get('tab')
  const activeTab: TabId = isTabId(requestedTab) ? requestedTab : 'network'

  return (
    <section className="project-workspace">
      <p className="back-link">
        <Link to="/">← Back to projects</Link>
      </p>

      <div className="project-hero">
        <div>
          <span className="eyebrow">Intersection project</span>
          <h1>{project?.name ?? 'Loading project…'}</h1>
          <p className="page-intro">
            Follow the four steps below to review the intersection, add counts,
            run the analysis, and get a practical traffic plan.
          </p>
        </div>
        {project !== null ? (
          <span className="status-badge">{project.status}</span>
        ) : null}
      </div>

      {project !== null ? (
        <details className="project-details">
          <summary>Project details and settings</summary>
          <div className="project-details-content">
            <dl>
              <div><dt>Created</dt><dd>{formatCreatedAt(project.created_at)}</dd></div>
              <div>
                <dt>Map source</dt>
                <dd>{project.source === 'bbox' ? 'Selected map area' : 'Uploaded OSM file'}</dd>
              </div>
              <div><dt>Project ID</dt><dd><code>{project.id}</code></dd></div>
              {project.junction_id !== null ? (
                <div><dt>Junction ID</dt><dd><code>{project.junction_id}</code></dd></div>
              ) : null}
            </dl>
            <ConfirmDelete
              projectId={project.id}
              projectName={project.name}
              label="Delete project"
              onDeleted={() => navigate('/')}
            />
          </div>
        </details>
      ) : null}

      {loadError !== null ? (
        <ErrorNote error={loadError} title="Could not load the project" />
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
            <span className="tab-step">{tab.step}</span>
            <span>{tab.label}</span>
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
      {activeTab === 'plans' ? (
        <PlansPage projectId={projectId} projectName={project?.name ?? null} />
      ) : null}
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
    <section className="state-page">
      <span className="spinner spinner-large" aria-hidden="true" />
      <h1>Getting things ready…</h1>
      <p className="page-intro">
        We’re checking whether live analysis is available. If not, you can
        still explore complete sample projects.
      </p>
      <span className="sr-only">{apiUrl}</span>
    </section>
  )
}

/** The global offline banner: honest state, one retry, always on screen. */
function OfflineBanner() {
  const { lastError, retry, retrying, apiUrl } = useDemoMode()
  const detail =
    lastError instanceof Error ? lastError.message : String(lastError ?? '')

  return (
    <div className="demo-banner" role="status">
      <div className="demo-banner-text">
        <strong>Sample mode</strong>
        <span>You’re viewing ready-made examples. Live editing is unavailable.</span>
        <span className="sr-only">Backend: {apiUrl}. {detail}</span>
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
      <AppNav />

      {state === 'offline' ? <OfflineBanner /> : null}

      {state === 'checking' ? (
        <Routes>
          <Route path="/help" element={<HelpPage />} />
          <Route path="/demo/:slug" element={<DemoProjectPage />} />
          <Route path="*" element={<CheckingBackend />} />
        </Routes>
      ) : online ? (
        <Routes>
          <Route path="/" element={<ProjectList />} />
          <Route path="/new" element={<ProjectCreate />} />
          <Route path="/help" element={<HelpPage />} />
          <Route path="/p/:id" element={<ProjectPage />} />
          <Route path="/demo/:slug" element={<DemoProjectPage />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      ) : (
        <Routes>
          <Route path="/" element={<DemoList />} />
          <Route path="/help" element={<HelpPage />} />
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

      <AppFooter />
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
