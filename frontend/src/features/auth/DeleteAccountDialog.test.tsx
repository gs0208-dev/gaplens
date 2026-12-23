import { screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'

import { useAuthStore } from '@/features/auth/store'
import { DOCUMENT_LIST, emptyDocumentList, problem, stubApi } from '@/test/fetch'
import { SIGNED_IN } from '@/test/fixtures'
import { renderApp, resetClientState } from '@/test/render'

const DELETE_ME = 'DELETE /api/v1/auth/me'

beforeEach(resetClientState)

type Routes = Parameters<typeof stubApi>[0]

async function openDialog(routes: Routes) {
  const fake = stubApi({ ...SIGNED_IN, [DOCUMENT_LIST]: emptyDocumentList, ...routes })
  const page = renderApp('/documents')
  await page.user.click(await screen.findByRole('button', { name: 'Account' }))
  await page.user.click(await screen.findByRole('menuitem', { name: 'Delete account' }))
  const dialog = await screen.findByRole('alertdialog', { name: 'Delete your account?' })
  return { fake, dialog, ...page }
}

describe('deleting the account', () => {
  it('asks for the password before sending anything', async () => {
    const { fake, dialog, user } = await openDialog({})

    await user.click(within(dialog).getByRole('button', { name: 'Delete account' }))

    expect(await within(dialog).findByText('Enter your password.')).toBeInTheDocument()
    expect(fake.to('/api/v1/auth/me')).toHaveLength(0)
  })

  it('shows a wrong password on the field and keeps the session', async () => {
    const { dialog, user } = await openDialog({
      [DELETE_ME]: () => problem(403, 'invalid_password', 'The password is incorrect.'),
    })

    await user.type(within(dialog).getByLabelText('Password'), 'not-it')
    await user.click(within(dialog).getByRole('button', { name: 'Delete account' }))

    expect(await within(dialog).findByText('The password is incorrect.')).toBeInTheDocument()
    expect(useAuthStore.getState().status).toBe('authenticated')
  })

  it('sends the password, ends the session and shows sign-in', async () => {
    const { fake, dialog, user } = await openDialog({ [DELETE_ME]: () => ({ status: 204 }) })

    await user.type(within(dialog).getByLabelText('Password'), 'correct horse')
    await user.click(within(dialog).getByRole('button', { name: 'Delete account' }))

    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(fake.to('/api/v1/auth/me')[0]?.body).toEqual({ password: 'correct horse' })
    expect(useAuthStore.getState()).toMatchObject({ status: 'anonymous', accessToken: null })
  })

  it('shows other failures in words', async () => {
    const { dialog, user } = await openDialog({
      [DELETE_ME]: () => ({ networkError: true }),
    })

    await user.type(within(dialog).getByLabelText('Password'), 'correct horse')
    await user.click(within(dialog).getByRole('button', { name: 'Delete account' }))

    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Could not reach the server')
  })
})
