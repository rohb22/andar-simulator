import { expect, it } from 'vitest'

import { ApiError, apiErrorFromBody } from './client'

// Smoke test only: no network. Proves the error path every page relies on —
// a non-2xx body becomes a typed ApiError carrying the contract's envelope.
const CANNED_ENVELOPE = {
  error: { code: 'VALIDATION', message: 'x', details: ['a'] },
}

it('parses the shared error envelope into an ApiError', () => {
  const error = apiErrorFromBody(CANNED_ENVELOPE, 400)

  expect(error).toBeInstanceOf(ApiError)
  expect(error).toBeInstanceOf(Error)
  expect(error.name).toBe('ApiError')
  expect(error.code).toBe('VALIDATION')
  expect(error.message).toBe('x')
  expect(error.details).toEqual(['a'])
  expect(error.status).toBe(400)
  expect(error.csvErrors).toEqual([])
})
