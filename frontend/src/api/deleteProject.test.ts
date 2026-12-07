/**
 * Task A.2: the typed `DELETE /projects/{id}` client, which the ConfirmDelete
 * control calls. Node-only and DOM-light — `fetch` is stubbed, so these tests
 * prove exactly what the button depends on: the HTTP method and path, the 204
 * path, and the shared envelope → `ApiError` mapping for 409 and 404.
 *
 * `client.ts` captures `VITE_API_URL` at import time, so the variable is stubbed
 * BEFORE the module is loaded (hence the dynamic import): the base URL of the
 * recorded request is then known regardless of any local `.env`.
 */

import { afterEach, expect, it, vi } from 'vitest'

vi.stubEnv('VITE_API_URL', 'http://api.test')
const client = await import('./client')

const PROJECT_ID = 'p_1234abcd'
const DELETE_URL = `http://api.test/projects/${PROJECT_ID}`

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

it('resolves on 204 and calls DELETE /projects/<id>', async () => {
  const fetchMock = stubFetch(new Response(null, { status: 204 }))

  await expect(client.deleteProject(PROJECT_ID)).resolves.toBeUndefined()

  expect(fetchMock).toHaveBeenCalledTimes(1)
  const [url, init] = fetchMock.mock.calls[0]
  expect(url).toBe(DELETE_URL)
  expect(init?.method).toBe('DELETE')
})

it('maps a 409 JOB_RUNNING envelope to an ApiError', async () => {
  const message =
    'job j_1234abcd is still running for this project; wait for it to finish ' +
    '(or let it fail) before deleting'
  const details = ['active job: j_1234abcd (simulate, running)']
  stubFetch(
    new Response(JSON.stringify({ error: { code: 'JOB_RUNNING', message, details } }), {
      status: 409,
    }),
  )

  const attempt = client.deleteProject(PROJECT_ID)

  await expect(attempt).rejects.toBeInstanceOf(client.ApiError)
  // Message and details survive untouched: ConfirmDelete renders them verbatim.
  await expect(attempt).rejects.toMatchObject({
    code: 'JOB_RUNNING',
    message,
    details,
    status: 409,
  })
})

it('maps a 404 envelope to NOT_FOUND', async () => {
  const message = "no project has the id 'p_deadbeef'"
  stubFetch(
    new Response(JSON.stringify({ error: { code: 'NOT_FOUND', message, details: [] } }), {
      status: 404,
    }),
  )

  await expect(client.deleteProject('p_deadbeef')).rejects.toMatchObject({
    code: 'NOT_FOUND',
    message,
    details: [],
    status: 404,
  })
})
