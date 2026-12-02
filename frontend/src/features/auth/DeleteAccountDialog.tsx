import { zodResolver } from '@hookform/resolvers/zod'
import { Loader2, UserX } from 'lucide-react'
import { useState } from 'react'
import { useForm } from 'react-hook-form'

import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import {
  Form,
  FormControl,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from '@/components/ui/form'
import { Input } from '@/components/ui/input'
import { ApiError } from '@/lib/api'

import { describeError, type DescribedError } from './errors'
import { FormErrorSummary } from './fields'
import { useDeleteAccount } from './hooks'
import { deleteAccountFormSchema, type DeleteAccountFormValues } from './schemas'

/** Asks for the password, because deleting the account removes every document for good. */
export function DeleteAccountDialog() {
  const [open, setOpen] = useState(false)
  const [summary, setSummary] = useState<DescribedError | null>(null)
  const deletion = useDeleteAccount()
  const form = useForm<DeleteAccountFormValues>({
    resolver: zodResolver(deleteAccountFormSchema),
    defaultValues: { password: '' },
  })

  function handleOpenChange(next: boolean) {
    if (!next) {
      form.reset()
      setSummary(null)
    }
    setOpen(next)
  }

  async function onSubmit(values: DeleteAccountFormValues) {
    setSummary(null)
    try {
      // On success the session is gone and the router moves to sign-in.
      await deletion.mutateAsync(values.password)
    } catch (error) {
      if (error instanceof ApiError && error.code === 'invalid_password') {
        form.setError('password', { type: 'server', message: error.detail }, { shouldFocus: true })
      } else {
        setSummary(describeError(error))
      }
    }
  }

  const pending = form.formState.isSubmitting

  return (
    <AlertDialog open={open} onOpenChange={handleOpenChange}>
      <AlertDialogTrigger asChild>
        <Button variant="outline" size="sm">
          <UserX aria-hidden="true" />
          Delete account
        </Button>
      </AlertDialogTrigger>
      <AlertDialogContent>
        <Form {...form}>
          <form onSubmit={form.handleSubmit(onSubmit)} noValidate className="space-y-4">
            <AlertDialogHeader>
              <AlertDialogTitle>Delete your account?</AlertDialogTitle>
              <AlertDialogDescription>
                Your documents, gap reports and chat history are removed and cannot be restored.
                Enter your password to confirm.
              </AlertDialogDescription>
            </AlertDialogHeader>
            {summary === null ? null : <FormErrorSummary error={summary} />}
            <FormField
              control={form.control}
              name="password"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>Password</FormLabel>
                  <FormControl>
                    <Input type="password" autoComplete="current-password" {...field} />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
            <AlertDialogFooter>
              <AlertDialogCancel disabled={pending}>Cancel</AlertDialogCancel>
              <Button type="submit" variant="destructive" disabled={pending}>
                {pending && <Loader2 aria-hidden="true" className="animate-spin" />}
                Delete account
              </Button>
            </AlertDialogFooter>
          </form>
        </Form>
      </AlertDialogContent>
    </AlertDialog>
  )
}
