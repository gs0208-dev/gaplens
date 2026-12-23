import { screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { useThemeStore } from '@/features/theme/store'
import { expectNoAxeViolations } from '@/test/axe'
import { DOCUMENT_LIST, emptyDocumentList, problem, stubApi } from '@/test/fetch'
import {
  analysis,
  chunk,
  citation,
  documentDetails,
  documentSummary,
  finding,
  message,
  SIGNED_IN,
} from '@/test/fixtures'
import { renderApp, resetClientState } from '@/test/render'

const ID = 'doc-1'
const NO_SESSION = {
  'POST /api/v1/auth/refresh': () => problem(401, 'invalid_refresh_token', 'No session.'),
}
const SECTION = chunk({ id: 'chunk-a', section_label: '3.1-3.5' })

function workspace() {
  return {
    ...SIGNED_IN,
    [`GET /api/v1/documents/${ID}`]: () => ({
      body: { document: documentDetails({ id: ID, title: 'Refund SOP' }) },
    }),
    [`GET /api/v1/documents/${ID}/chunks`]: () => ({ body: { items: [SECTION] } }),
    [`GET /api/v1/documents/${ID}/threads?limit=1`]: () => ({
      body: {
        items: [
          {
            id: 't-1',
            title: 'Who approves',
            created_at: '2026-11-01T09:00:00Z',
            updated_at: '2026-11-01T09:05:00Z',
          },
        ],
        next_cursor: null,
      },
    }),
    'GET /api/v1/threads/t-1/messages?limit=100': () => ({
      body: {
        items: [
          message({ role: 'user', content: 'Who approves refunds?', grounded: null }),
          message({ citations: [citation()] }),
          message({ content: 'This is not found in the document.', grounded: false }),
        ],
        next_cursor: null,
      },
    }),
    [`GET /api/v1/documents/${ID}/analyses/latest`]: () => ({
      body: {
        analysis: analysis({
          findings_count: 2,
          findings: [
            finding({ citations: [citation()] }),
            finding({ kind: 'missing', severity: 'low', title: 'No owner for disputes' }),
          ],
        }),
      },
    }),
  }
}

const THEMES = ['light', 'dark'] as const

beforeEach(resetClientState)
afterEach(() => {
  document.documentElement.classList.remove('dark')
  useThemeStore.setState({ choice: 'system' })
})

describe.each(THEMES)('axe finds no violations in the %s theme', (theme) => {
  beforeEach(() => useThemeStore.setState({ choice: theme }))

  it('on sign in and register', async () => {
    stubApi(NO_SESSION)
    const { router } = renderApp('/login')
    await screen.findByRole('heading', { name: 'Sign in' })
    expect(document.documentElement.classList.contains('dark')).toBe(theme === 'dark')
    await expectNoAxeViolations()

    await router.navigate('/register')
    await screen.findByRole('heading', { name: 'Create an account' })
    await expectNoAxeViolations()
  })

  it('on the documents list, its actions menu and the upload dialog', async () => {
    stubApi({
      ...SIGNED_IN,
      [DOCUMENT_LIST]: () => ({
        body: {
          items: [
            documentSummary({ title: 'Refund SOP' }),
            documentSummary({ title: 'Onboarding checklist', status: 'failed' }),
          ],
          next_cursor: null,
        },
      }),
    })
    const { user } = renderApp('/documents')
    await screen.findByRole('link', { name: 'Refund SOP' })
    await expectNoAxeViolations()

    await user.click(screen.getByRole('button', { name: 'Actions for Refund SOP' }))
    await screen.findByRole('menu')
    await expectNoAxeViolations()
    await user.keyboard('{Escape}')

    await user.click(screen.getByRole('button', { name: 'Upload document' }))
    await screen.findByRole('dialog')
    await expectNoAxeViolations()
  })

  it('on the empty documents list and the account menu', async () => {
    stubApi({ ...SIGNED_IN, [DOCUMENT_LIST]: emptyDocumentList })
    const { user } = renderApp('/documents')
    await screen.findByRole('heading', { name: 'Documents' })
    await expectNoAxeViolations()

    await user.click(screen.getByRole('button', { name: 'Account' }))
    await screen.findByRole('menu')
    await expectNoAxeViolations()

    await user.click(screen.getByRole('menuitem', { name: 'Delete account' }))
    await screen.findByRole('alertdialog')
    await expectNoAxeViolations()
  })

  it('on the workspace with a finding open, and on the chat', async () => {
    stubApi(workspace())
    const { user } = renderApp(`/documents/${ID}`)
    await screen.findByRole('heading', { name: 'Refund SOP' })
    await user.click(await screen.findByRole('button', { name: /Refund limit differs/ }))
    await expectNoAxeViolations()

    await user.click(screen.getByRole('tab', { name: 'Chat' }))
    await screen.findByText('This is not found in the document.')
    await expectNoAxeViolations()
  })

  it('on the not-found page', async () => {
    stubApi(NO_SESSION)
    renderApp('/no-such-page')
    await screen.findByRole('heading', { name: 'Page not found' })
    await expectNoAxeViolations()
  })

  it('on the server unreachable page', async () => {
    stubApi({ 'POST /api/v1/auth/refresh': () => ({ networkError: true }) })
    renderApp('/documents')
    await screen.findByRole('heading', { name: 'The server cannot be reached' })
    await expectNoAxeViolations()
  })
})

describe('keyboard use', () => {
  it('opens the account menu, changes the theme and returns focus to the trigger', async () => {
    stubApi({ ...SIGNED_IN, [DOCUMENT_LIST]: emptyDocumentList })
    const { user } = renderApp('/documents')
    const account = await screen.findByRole('button', { name: 'Account' })

    account.focus()
    await user.keyboard('{Enter}')
    const menu = await screen.findByRole('menu')
    await user.click(within(menu).getByRole('menuitemradio', { name: 'Dark' }))
    expect(document.documentElement.classList.contains('dark')).toBe(true)

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
    expect(account).toHaveFocus()
  })

  it('reaches delete account from the menu and returns focus to the trigger on cancel', async () => {
    stubApi({ ...SIGNED_IN, [DOCUMENT_LIST]: emptyDocumentList })
    const { user } = renderApp('/documents')
    const account = await screen.findByRole('button', { name: 'Account' })

    account.focus()
    await user.keyboard('{Enter}')
    await screen.findByRole('menu')
    // Arrow down to the item instead of clicking it.
    const item = screen.getByRole('menuitem', { name: 'Delete account' })
    while (document.activeElement !== item) {
      await user.keyboard('{ArrowDown}')
    }
    await user.keyboard('{Enter}')
    const dialog = await screen.findByRole('alertdialog')
    expect(within(dialog).getByLabelText('Password')).toBeInTheDocument()

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(account).toHaveFocus()
  })

  it('opens the upload dialog with Enter and returns focus to the button on Escape', async () => {
    stubApi({ ...SIGNED_IN, [DOCUMENT_LIST]: emptyDocumentList })
    const { user } = renderApp('/documents')
    await screen.findByRole('heading', { name: 'Documents' })
    const upload = screen.getByRole('button', { name: 'Upload document' })

    upload.focus()
    await user.keyboard('{Enter}')
    await screen.findByRole('dialog')
    await user.keyboard('{Escape}')

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(upload).toHaveFocus()
  })

  it('expands a finding with Space and tabs to its quote', async () => {
    stubApi(workspace())
    const { user } = renderApp(`/documents/${ID}`)
    const row = await screen.findByRole('button', { name: /Refund limit differs/ })

    row.focus()
    await user.keyboard(' ')
    expect(row).toHaveAttribute('aria-expanded', 'true')

    await user.tab()
    expect(document.activeElement).toHaveTextContent('3.1-3.5')
  })
})
