import { describe, expect, it } from 'vitest'

import { ApiError } from './api'
import { retryTransient } from './query-client'

function apiError(status: number, code: string): ApiError {
  return new ApiError({
    status,
    code,
    detail: 'x',
    requestId: null,
    fieldErrors: [],
    retryAfterSeconds: null,
  })
}

describe('retryTransient', () => {
  it.each([
    [0, 'network_error'],
    [502, 'bad_gateway'],
    [503, 'service_unavailable'],
    [504, 'gateway_timeout'],
  ])('retries a %i %s twice, then stops', (status, code) => {
    const error = apiError(status, code)
    expect([0, 1, 2].map((count) => retryTransient(count, error))).toEqual([true, true, false])
  })

  it.each([
    [400, 'validation_error'],
    [401, 'invalid_access_token'],
    [404, 'document_not_found'],
    [429, 'rate_limited'],
    [500, 'internal_error'],
  ])('never retries a %i %s', (status, code) => {
    expect(retryTransient(0, apiError(status, code))).toBe(false)
  })

  it('never retries an error that did not come from the API', () => {
    expect(retryTransient(0, new Error('bug'))).toBe(false)
  })
})
