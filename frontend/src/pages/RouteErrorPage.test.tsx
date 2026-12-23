import { screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { expectNoAxeViolations } from '@/test/axe'
import { DOCUMENT_LIST, emptyDocumentList, stubApi } from '@/test/fetch'
import { SIGNED_IN } from '@/test/fixtures'
import { renderApp, resetClientState } from '@/test/render'

vi.mock('@/pages/DocumentsPage', () => ({
  DocumentsPage: () => {
    throw new Error('render failed: secret detail')
  },
}))

beforeEach(resetClientState)

describe('a page that fails to render', () => {
  it('shows the error page with a way out and never the error itself', async () => {
    // React and the router report the error on the console; that is expected here.
    vi.spyOn(console, 'error').mockImplementation(() => undefined)
    vi.spyOn(console, 'warn').mockImplementation(() => undefined)
    stubApi({ ...SIGNED_IN, [DOCUMENT_LIST]: emptyDocumentList })

    renderApp('/documents')

    expect(
      await screen.findByRole('heading', { name: 'Something went wrong on this page' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Reload page' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Go to documents' })).toHaveAttribute(
      'href',
      '/documents',
    )
    expect(screen.queryByText(/secret detail/)).not.toBeInTheDocument()
    await expectNoAxeViolations()
  })
})
