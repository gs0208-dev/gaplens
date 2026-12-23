import { RotateCw } from 'lucide-react'
import { Link } from 'react-router'

import { Button } from '@/components/ui/button'

/**
 * The router shows this when a page fails to render. The error itself is never shown: its
 * message is for developers and could contain data.
 */
export function RouteErrorPage() {
  return (
    <main className="mx-auto w-full max-w-form px-4 py-12">
      <p className="mb-8 text-xl font-semibold">GapLens</p>
      <div role="alert" className="space-y-2">
        <h1 className="text-2xl font-semibold">Something went wrong on this page</h1>
        <p className="text-muted-foreground">
          Reload the page to try again. Your documents and reports are not affected.
        </p>
      </div>
      <div className="mt-6 flex items-center gap-4">
        <Button onClick={() => window.location.reload()}>
          <RotateCw aria-hidden="true" />
          Reload page
        </Button>
        <Link to="/documents" className="text-primary underline underline-offset-4">
          Go to documents
        </Link>
      </div>
    </main>
  )
}
