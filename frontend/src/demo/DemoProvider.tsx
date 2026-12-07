/**
 * Backend health context for demo mode (Task 4.8, AGENTS.md §11).
 *
 * On mount the app asks `/health` once, with a 3 s deadline. A failure (or no
 * answer at all) flips the whole UI to read-only demo mode; the header banner's
 * "Retry connection" button re-probes and switches back to live the moment the
 * backend answers again.
 *
 * The probe is the only network call here: no page data is fetched for the
 * demo path, and every failure is caught — a dead backend must never produce an
 * unhandled rejection or a blank screen.
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react'

import { health } from '../api/client'
import type { HealthResponse } from '../api/types'
import {
  withTimeout,
  type BackendState,
  type TimeoutTask,
} from '../lib/demoMode'

/** Task 4.8: the `/health` probe gives up after 3 s. */
export const HEALTH_TIMEOUT_MS = 3000

/** `VITE_API_URL`, shown in the banner so the reader knows what is unreachable. */
const API_URL = (() => {
  const raw = import.meta.env.VITE_API_URL
  if (typeof raw !== 'string' || raw.trim() === '') {
    return '(VITE_API_URL is not set)'
  }
  return raw.trim().replace(/\/+$/, '')
})()

export interface DemoModeContextValue {
  state: BackendState
  /** True while a "Retry connection" probe is in flight. */
  retrying: boolean
  /** Why the last probe failed; null after a success. */
  lastError: unknown
  /** The configured API base URL (or a clear placeholder). */
  apiUrl: string
  /** Re-check `/health`; switches back to live when it answers. */
  retry: () => void
  /** True only when the backend answered `/health`. */
  online: boolean
}

const DemoModeContext = createContext<DemoModeContextValue | null>(null)

export function DemoProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<BackendState>('checking')
  const [retrying, setRetrying] = useState(false)
  const [lastError, setLastError] = useState<unknown>(null)

  // Each probe gets an id: a cancelled StrictMode probe must not report its
  // own cancellation as "offline" after the second probe has started.
  const runId = useRef(0)
  const taskRef = useRef<TimeoutTask<HealthResponse> | null>(null)
  const mounted = useRef(true)

  const check = useCallback((mode: 'initial' | 'retry') => {
    const id = runId.current + 1
    runId.current = id

    taskRef.current?.cancel()

    if (mode === 'retry') {
      setRetrying(true)
    } else {
      setState('checking')
    }

    const task = withTimeout(HEALTH_TIMEOUT_MS, (signal) => health(signal))
    taskRef.current = task

    task.promise
      .then(() => {
        if (!mounted.current || runId.current !== id) return
        setLastError(null)
        setState('live')
      })
      .catch((error: unknown) => {
        if (!mounted.current || runId.current !== id) return
        // Handled, not thrown: the banner explains the failure.
        setLastError(error)
        setState('offline')
      })
      .finally(() => {
        if (!mounted.current || runId.current !== id) return
        setRetrying(false)
      })
  }, [])

  useEffect(() => {
    mounted.current = true
    check('initial')

    return () => {
      mounted.current = false
      taskRef.current?.cancel()
    }
  }, [check])

  const retry = useCallback(() => {
    check('retry')
  }, [check])

  const value: DemoModeContextValue = {
    state,
    retrying,
    lastError,
    apiUrl: API_URL,
    retry,
    online: state === 'live',
  }

  return (
    <DemoModeContext.Provider value={value}>
      {children}
    </DemoModeContext.Provider>
  )
}

/** The provider's value; throws if a page is rendered outside the provider. */
export function useDemoMode(): DemoModeContextValue {
  const value = useContext(DemoModeContext)
  if (value === null) {
    throw new Error('useDemoMode must be used inside <DemoProvider>')
  }
  return value
}
