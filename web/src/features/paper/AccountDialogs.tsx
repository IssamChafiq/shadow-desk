import { useQueryClient } from '@tanstack/react-query'
import { type FormEvent, useState } from 'react'
import { toast } from 'sonner'

import { getListPaperAccountsQueryKey, useArchivePaperAccount, useUpdatePaperAccount } from '@/api/generated/endpoints/paper/paper'
import type { PaperAccountOut } from '@/api/generated/model'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { type MappedProblem, mapProblem } from '@/lib/schemaForm/problems'

const NO_ERRORS: MappedProblem = { fields: {}, form: [] }

interface AccountDialogProps {
  account: PaperAccountOut
  onClose: () => void
}

function Problems({ messages }: { messages: string[] }) {
  if (messages.length === 0) return null
  return (
    <div role="alert" className="text-sm text-destructive">
      {messages.map((message) => (
        <p key={message}>{message}</p>
      ))}
    </div>
  )
}

/** Change an account's label and colour; its frozen config and journal stay as they are. */
export function RenameDialog({ account, onClose }: AccountDialogProps) {
  const queryClient = useQueryClient()
  const update = useUpdatePaperAccount()
  const [name, setName] = useState(account.name)
  const [colour, setColour] = useState(account.colour)
  const [errors, setErrors] = useState<MappedProblem>(NO_ERRORS)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setErrors(NO_ERRORS)
    const response = await update.mutateAsync({ accountId: account.id, data: { name: name.trim(), colour } })
    if (response.status === 200) {
      toast.success(`Paper account ${response.data.name} updated`)
      await queryClient.invalidateQueries({ queryKey: getListPaperAccountsQueryKey() })
      onClose()
    } else {
      setErrors(mapProblem(response.data, (path) => path === 'name' || path === 'colour'))
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <form onSubmit={submit} className="space-y-4" noValidate>
          <DialogHeader>
            <DialogTitle>Rename account</DialogTitle>
            <DialogDescription>Only the name and colour change. The config and journal stay as they are.</DialogDescription>
          </DialogHeader>
          <div className="space-y-1.5">
            <Label htmlFor="rename-name">Name</Label>
            <Input id="rename-name" value={name} maxLength={80} aria-invalid={Boolean(errors.fields.name)} onChange={(e) => setName(e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="rename-colour">Colour</Label>
            <Input id="rename-colour" type="color" className="w-20" value={colour} onChange={(e) => setColour(e.target.value)} />
          </div>
          <Problems messages={[...Object.values(errors.fields), ...errors.form]} />
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={update.isPending}>
              {update.isPending ? 'Saving…' : 'Save'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** Confirm stopping an account. Archiving never deletes its journal. */
export function ArchiveDialog({ account, onClose }: AccountDialogProps) {
  const queryClient = useQueryClient()
  const archive = useArchivePaperAccount()
  const [errors, setErrors] = useState<MappedProblem>(NO_ERRORS)

  const confirm = async () => {
    setErrors(NO_ERRORS)
    const response = await archive.mutateAsync({ accountId: account.id })
    if (response.status === 200) {
      toast.success(`Paper account ${response.data.name} archived`)
      await queryClient.invalidateQueries({ queryKey: getListPaperAccountsQueryKey() })
      onClose()
    } else {
      setErrors(mapProblem(response.data, () => false))
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Archive {account.name}?</DialogTitle>
          <DialogDescription>
            The account stops advancing. Nothing is deleted: its journal stays readable.
          </DialogDescription>
        </DialogHeader>
        <Problems messages={errors.form} />
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="destructive" disabled={archive.isPending} onClick={() => void confirm()}>
            Archive account
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
