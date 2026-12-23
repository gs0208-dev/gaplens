import { Loader2, RefreshCw } from 'lucide-react'
import { useState } from 'react'

import { Button } from '@/components/ui/button'
import { refreshSession } from '@/features/auth/refresh'

/** Shown when the server gave no answer about the session, instead of sending the user to sign in. */
export function ServerUnreachablePage() {
  const [checking, setChecking] = useState(false)

  async function tryAgain() {
    setChecking(true)
    try {
      await refreshSession()
    } finally {
      setChecking(false)
    }
  }

  return (
    <main className="mx-auto flex min-h-screen w-full max-w-form flex-col justify-center px-4 py-12">
      <p className="mb-8 text-xl font-semibold">GapLens</p>
      <div role="alert" className="space-y-2">
        <h1 className="text-2xl font-semibold">The server cannot be reached</h1>
        <p className="text-muted-foreground">
          Your documents are safe. Check your connection, then try again. If it keeps happening, the
          service may be down for a few minutes.
        </p>
      </div>
      <Button className="mt-6 self-start" onClick={() => void tryAgain()} disabled={checking}>
        {checking ? (
          <Loader2 aria-hidden="true" className="animate-spin" />
        ) : (
          <RefreshCw aria-hidden="true" />
        )}
        Try again
      </Button>
    </main>
  )
}
