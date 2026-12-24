import { useQueryClient } from '@tanstack/react-query'
import { type FormEvent, useState } from 'react'
import { toast } from 'sonner'

import { getGetSettingsQueryKey } from '@/api/generated/endpoints/settings/settings'
import { getGetVaultQueryKey, useUnlockVault } from '@/api/generated/endpoints/vault/vault'
import type { VaultOut } from '@/api/generated/model'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { formatSession } from '@/lib/format'
import { type MappedProblem, mapProblem } from '@/lib/schemaForm/problems'

const NO_ERRORS: MappedProblem = { fields: {}, form: [] }
/** The API's limits on the reason, counted after it strips surrounding whitespace. */
const MIN_REASON = 10
const MAX_REASON = 500
const WORD = 'unlock'

/** Confirm opening the vault. It cannot be undone, so it takes a reason and a typed word. */
export function UnlockDialog({ vault, onClose }: { vault: VaultOut; onClose: () => void }) {
  const queryClient = useQueryClient()
  const unlock = useUnlockVault()
  const [reason, setReason] = useState('')
  const [word, setWord] = useState('')
  const [errors, setErrors] = useState<MappedProblem>(NO_ERRORS)
  const length = [...reason.trim()].length
  const ready = length >= MIN_REASON && length <= MAX_REASON && word.trim().toLowerCase() === WORD

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!ready || unlock.isPending) return
    setErrors(NO_ERRORS)
    try {
      const response = await unlock.mutateAsync({ data: { reason: reason.trim() } })
      // Refresh after a refusal too: "already unlocked" means what is on screen is old.
      void queryClient.invalidateQueries({ queryKey: getGetVaultQueryKey() })
      void queryClient.invalidateQueries({ queryKey: getGetSettingsQueryKey() })
      if (response.status === 200) {
        queryClient.setQueryData(getGetVaultQueryKey(), response)
        toast.success('Vault unlocked')
        onClose()
      } else {
        setErrors(mapProblem(response.data, (path) => path === 'reason'))
      }
    } catch {
      setErrors({ fields: {}, form: ['The request failed. Check the vault state before trying again.'] })
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <form onSubmit={submit} className="space-y-4" noValidate>
          <DialogHeader>
            <DialogTitle>Unlock the vault?</DialogTitle>
            <DialogDescription>
              This opens {formatSession(vault.start)} to {formatSession(vault.end)} to research. It is permanent and is logged with your reason.
            </DialogDescription>
          </DialogHeader>
          <p className="text-sm text-muted-foreground">
            Every run and study made afterwards is tagged post-vault. The vault is the only data no choice was made on, so the only honest final
            test. Once you have looked, your choices may follow what you saw, and a good result on it proves much less.
          </p>
          <div className="space-y-1.5">
            <Label htmlFor="unlock-reason">Reason</Label>
            <Textarea
              id="unlock-reason"
              rows={3}
              value={reason}
              maxLength={MAX_REASON}
              aria-invalid={Boolean(errors.fields.reason)}
              aria-describedby={errors.fields.reason ? 'unlock-reason-help unlock-reason-error' : 'unlock-reason-help'}
              onChange={(e) => setReason(e.target.value)}
            />
            <p id="unlock-reason-help" className="text-xs text-muted-foreground">
              {MIN_REASON} to {MAX_REASON} characters, not counting spaces at either end.
            </p>
            {errors.fields.reason && (
              <p id="unlock-reason-error" role="alert" className="text-xs text-destructive">
                {errors.fields.reason}
              </p>
            )}
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="unlock-word">Type "{WORD}" to confirm</Label>
            <Input id="unlock-word" value={word} autoComplete="off" onChange={(e) => setWord(e.target.value)} />
          </div>
          {errors.form.length > 0 && (
            <div role="alert" className="text-sm text-destructive">
              {errors.form.map((message) => (
                <p key={message}>{message}</p>
              ))}
            </div>
          )}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" variant="destructive" disabled={!ready || unlock.isPending}>
              {unlock.isPending ? 'Unlocking…' : 'Unlock the vault'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
