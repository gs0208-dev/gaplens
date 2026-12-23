import { screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'

import { useAuthStore } from '@/features/auth/store'
import {
  DOCUMENT_LIST,
  emptyDocumentList,
  problem,
  stubApi,
  tokenResponse,
  USER,
} from '@/test/fetch'
import { documentSummary } from '@/test/fixtures'
import { renderApp, resetClientState } from '@/test/render'

const REFRESH = 'POST /api/v1/auth/refresh'
const LOGOUT = 'POST /api/v1/auth/logout'
const noSession = () => problem(401, 'invalid_refresh_token', 'Your session is no longer valid.')

beforeEach(resetClientState)

describe('restoring the session on load', () => {
  it('shows the signed-in page when the refresh cookie is still good', async () => {
    const fake = stubApi({ [DOCUMENT_LIST]: emptyDocumentList, [REFRESH]: () => tokenResponse() })

    const { user } = renderApp('/documents')

    expect(await screen.findByRole('heading', { name: 'Documents' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Account' }))
    expect(await screen.findByText(USER.email)).toBeInTheDocument()
    // StrictMode runs the start-up effect twice. One request must still be enough.
    expect(fake.to('/api/v1/auth/refresh')).toHaveLength(1)
  })

  it('shows a loading skeleton, not the login page, while it waits', async () => {
    let release: () => void = () => {}
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    stubApi({
      [DOCUMENT_LIST]: emptyDocumentList,
      [REFRESH]: async () => {
        await gate
        return tokenResponse()
      },
    })

    renderApp('/documents')

    expect(screen.getByRole('status', { name: 'Loading' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Sign in' })).not.toBeInTheDocument()
    release()
    expect(await screen.findByRole('heading', { name: 'Documents' })).toBeInTheDocument()
  })

  it('does not bounce through the login page while it waits, so a deep link survives a reload', async () => {
    stubApi({ [DOCUMENT_LIST]: emptyDocumentList, [REFRESH]: () => tokenResponse() })

    const { visited } = renderApp('/documents')

    expect(await screen.findByRole('heading', { name: 'Documents' })).toBeInTheDocument()
    expect(visited).not.toContain('/login')
  })

  it('goes to the login page without any error when there is no session', async () => {
    stubApi({ [DOCUMENT_LIST]: emptyDocumentList, [REFRESH]: noSession })

    renderApp('/documents')

    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
})

describe('when the server cannot be reached', () => {
  it('says so instead of showing sign-in, and recovers on try again', async () => {
    let reachable = false
    const fake = stubApi({
      [DOCUMENT_LIST]: emptyDocumentList,
      [REFRESH]: () => (reachable ? tokenResponse() : { networkError: true }),
    })
    const { user, visited } = renderApp('/documents')

    expect(
      await screen.findByRole('heading', { name: 'The server cannot be reached' }),
    ).toBeInTheDocument()
    expect(visited).not.toContain('/login')

    reachable = true
    await user.click(screen.getByRole('button', { name: 'Try again' }))

    expect(await screen.findByRole('heading', { name: 'Documents' })).toBeInTheDocument()
    expect(fake.to('/api/v1/auth/refresh')).toHaveLength(2)
  })

  it('retries a read that failed with a 503 and shows the result without an error', async () => {
    let calls = 0
    stubApi({
      [REFRESH]: () => tokenResponse(),
      [DOCUMENT_LIST]: () => {
        calls += 1
        return calls === 1
          ? problem(503, 'service_unavailable', 'Unavailable.')
          : { body: { items: [documentSummary({ title: 'Refund SOP' })], next_cursor: null } }
      },
    })

    renderApp('/documents')

    expect(await screen.findByRole('link', { name: 'Refund SOP' })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(calls).toBe(2)
  })
})

describe('routes', () => {
  it('sends a signed-in user from the login page to the documents page', async () => {
    stubApi({ [DOCUMENT_LIST]: emptyDocumentList, [REFRESH]: () => tokenResponse() })

    renderApp('/login')

    expect(await screen.findByRole('heading', { name: 'Documents' })).toBeInTheDocument()
  })

  it('sends a signed-in user from the register page to the documents page', async () => {
    stubApi({ [DOCUMENT_LIST]: emptyDocumentList, [REFRESH]: () => tokenResponse() })

    renderApp('/register')

    expect(await screen.findByRole('heading', { name: 'Documents' })).toBeInTheDocument()
  })

  it('shows a not-found page for an unknown path', async () => {
    stubApi({ [DOCUMENT_LIST]: emptyDocumentList, [REFRESH]: noSession })

    renderApp('/no-such-page')

    expect(await screen.findByRole('heading', { name: 'Page not found' })).toBeInTheDocument()
  })

  it('opens the login page at the root when signed out', async () => {
    stubApi({ [DOCUMENT_LIST]: emptyDocumentList, [REFRESH]: noSession })

    renderApp('/')

    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
  })
})

describe('signing out', () => {
  it('ends the session, forgets the token and returns to the login page', async () => {
    const fake = stubApi({
      [DOCUMENT_LIST]: emptyDocumentList,
      [REFRESH]: () => tokenResponse('token-to-forget'),
      [LOGOUT]: () => ({ status: 204 }),
    })
    const { user } = renderApp('/documents')

    await user.click(await screen.findByRole('button', { name: 'Account' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Sign out' }))

    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(fake.to('/api/v1/auth/logout')).toHaveLength(1)
    expect(fake.to('/api/v1/auth/logout')[0]?.headers.get('Authorization')).toBeNull()
    expect(useAuthStore.getState()).toMatchObject({ status: 'anonymous', accessToken: null })
  })

  it('still signs out on this device when the server cannot be reached', async () => {
    stubApi({
      [DOCUMENT_LIST]: emptyDocumentList,
      [REFRESH]: () => tokenResponse(),
      [LOGOUT]: () => ({ networkError: true }),
    })
    const { user } = renderApp('/documents')

    await user.click(await screen.findByRole('button', { name: 'Account' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Sign out' }))

    await waitFor(() => expect(useAuthStore.getState().accessToken).toBeNull())
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
  })
})
