import { QueryClient } from '@tanstack/react-query'

import { ApiError } from './api'

const MAX_RETRIES = 2
const TRANSIENT_STATUSES = new Set([502, 503, 504])

/**
 * Reads try again after a dropped connection or a gateway or service error, which a deploy or a
 * short outage causes. Never after a 4xx or a 500: the same request would fail the same way.
 * An expired access token is handled by the API client, not here.
 */
export function retryTransient(failureCount: number, error: unknown): boolean {
  if (failureCount >= MAX_RETRIES || !(error instanceof ApiError)) {
    return false
  }
  return error.code === 'network_error' || TRANSIENT_STATUSES.has(error.status)
}

// One shared client, so code outside React (the session refresh) can seed the same cache that
// the components read. Mutations keep the default of no retry: a POST must not be sent twice.
export const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: retryTransient, refetchOnWindowFocus: false } },
})
