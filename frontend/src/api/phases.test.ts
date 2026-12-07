/**
 * The typed `GET`/`POST /projects/{id}/phases` client the phase editor calls.
 * `fetch` is stubbed, so these prove the HTTP method/path, the full-list POST
 * body, and the shared envelope → `ApiError` mapping the editor renders.
 *
 * `client.ts` reads `VITE_API_URL` at import time, so the variable is stubbed
 * BEFORE the dynamic import (the base URL of the recorded request is then known
 * regardless of any local `.env`).
 */

import { afterEach, expect, it, vi } from 'vitest'

import type { PhasePlanRequest } from './types'

vi.stubEnv('VITE_API_URL', 'http://api.test')
const client = await import('./client')

const PROJECT_ID = 'p_1234abcd'
const PHASES_URL = `http://api.test/projects/${PROJECT_ID}/phases`

const BODY = {
  phases: [
    {
      id: 'p1',
      name: 'Northbound',
      movements: [['201', '-202']],
    },
  ],
  source: 'stored' as const,
  unassigned: [['203', '-204']] as [string, string][],
  warnings: ['approach 203 has no movements in this phase plan'],
}

/** Replace the global `fetch` with one canned response; return the spy. */
function stubFetch(response: Response) {
  const fetchMock = vi.fn(
    async (
      _url: string | URL | Request,
      _init?: RequestInit,
    ): Promise<Response> => response,
  )
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

afterEach(() => {
  vi.unstubAllGlobals()
})

it('GETs the phase plan and parses the stored/default shape', async () => {
  const fetchMock = stubFetch(
    new Response(JSON.stringify(BODY), { status: 200 }),
  )

  await expect(client.getPhases(PROJECT_ID)).resolves.toEqual(BODY)

  expect(fetchMock).toHaveBeenCalledTimes(1)
  const [url, init] = fetchMock.mock.calls[0]
  expect(url).toBe(PHASES_URL)
  expect(init?.method).toBe('GET')
})

it('POSTs the FULL list as JSON and returns the stored list', async () => {
  const fetchMock = stubFetch(
    new Response(JSON.stringify(BODY), { status: 200 }),
  )
  const body: PhasePlanRequest = {
    phases: [{ id: 'p1', name: 'Main Street', movements: [['201', '-202']] }],
  }

  await expect(client.savePhases(PROJECT_ID, body)).resolves.toEqual(BODY)

  const [url, init] = fetchMock.mock.calls[0]
  expect(url).toBe(PHASES_URL)
  expect(init?.method).toBe('POST')
  expect(init?.headers).toEqual({ 'Content-Type': 'application/json' })
  expect(JSON.parse(String(init?.body))).toEqual(body)
})

it('maps a 400 VALIDATION envelope to an ApiError with its details verbatim', async () => {
  const message =
    'a phase serves one approach — move 202 -> -203 to its own phase'
  const details = ['valid movements: 201 -> -202']
  stubFetch(
    new Response(
      JSON.stringify({ error: { code: 'VALIDATION', message, details } }),
      { status: 400 },
    ),
  )

  const attempt = client.savePhases(PROJECT_ID, { phases: [] })

  await expect(attempt).rejects.toBeInstanceOf(client.ApiError)
  await expect(attempt).rejects.toMatchObject({
    code: 'VALIDATION',
    message,
    details,
    status: 400,
  })
})
