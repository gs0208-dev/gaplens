import { CircleUserRound, LogOut, UserX } from 'lucide-react'
import { useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { ThemeChoiceItems } from '@/features/theme/ThemeMenu'

import { DeleteAccountDialog } from './DeleteAccountDialog'
import { useCurrentUser, useLogout } from './hooks'

/** Everything about the signed-in person in one menu, so the top bar fits at 360 px. */
export function AccountMenu() {
  const user = useCurrentUser()
  const logout = useLogout()
  const [deleting, setDeleting] = useState(false)
  const triggerRef = useRef<HTMLButtonElement>(null)

  return (
    <>
      {/* Not modal: a modal menu closing while the dialog opens can leave the page inert. */}
      <DropdownMenu modal={false}>
        <DropdownMenuTrigger asChild>
          <Button ref={triggerRef} variant="outline" size="sm">
            <CircleUserRound aria-hidden="true" />
            Account
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-56">
          <DropdownMenuLabel className="font-normal">
            <span className="block text-xs text-muted-foreground">Signed in as</span>
            <span className="block truncate">{user?.email}</span>
          </DropdownMenuLabel>
          <DropdownMenuSeparator />
          <ThemeChoiceItems />
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={() => setDeleting(true)}>
            <UserX aria-hidden="true" />
            Delete account
          </DropdownMenuItem>
          <DropdownMenuItem disabled={logout.isPending} onSelect={() => logout.mutate()}>
            <LogOut aria-hidden="true" />
            Sign out
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <DeleteAccountDialog open={deleting} onOpenChange={setDeleting} returnFocusTo={triggerRef} />
    </>
  )
}
