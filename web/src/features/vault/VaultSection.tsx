import { useQueryClient } from '@tanstack/react-query'
import { Lock, LockOpen } from 'lucide-react'
import { type FormEvent, useState } from 'react'
import { toast } from 'sonner'

import { getGetSettingsQueryKey, getSettings, useUpdateSettings } from '@/api/generated/endpoints/settings/settings'
import { getGetVaultQueryKey, useGetVault } from '@/api/generated/endpoints/vault/vault'
import { type SettingsResponse, type VaultOut, VaultOutSource } from '@/api/generated/model'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { UnlockDialog } from '@/features/vault/UnlockDialog'
import { formatDateTime, formatSession } from '@/lib/format'
import { type MappedProblem, mapProblem } from '@/lib/schemaForm/problems'

const NO_ERRORS: MappedProblem = { fields: {}, form: [] }

const SOURCE_TEXT: Record<VaultOutSource, string> = {
  [VaultOutSource.settings]: 'These are the dates set in the settings.',
  [VaultOutSource.first_paper_account]: 'Chosen by the app: the 12 months before your first paper account began.',
  [VaultOutSource.today]: 'Chosen by the app: the 12 months before today. It moves forward each day until you create a paper account.',
}

const FIELDS = [
  { name: 'start', label: 'Vault start' },
  { name: 'end', label: 'Vault end' },
] as const

type Edits = Partial<Record<'start' | 'end', string>>

function VaultStatus({ vault, onUnlock }: { vault: VaultOut; onUnlock: () => void }) {
  const Icon = vault.locked ? Lock : LockOpen
  return (
    <div className="space-y-2 text-sm">
      <p className="flex flex-wrap items-center gap-2">
        <span className="font-mono">
          {formatSession(vault.start)} to {formatSession(vault.end)}
        </span>
        <Badge variant={vault.locked ? 'secondary' : 'destructive'}>
          <Icon aria-hidden /> {vault.locked ? 'Locked' : 'Unlocked'}
        </Badge>
      </p>
      <p className="text-muted-foreground">{SOURCE_TEXT[vault.source]}</p>
      {vault.unlocks.length > 0 && <p className="text-muted-foreground">Because of an unlock, new runs and studies are tagged post-vault.</p>}
      {vault.locked && (
        <Button type="button" variant="outline" onClick={onUnlock}>
          <LockOpen className="size-4" aria-hidden /> Unlock the vault…
        </Button>
      )}
    </div>
  )
}

/** Every time the vault was opened. Entries cannot be changed or removed. */
function UnlockLog({ unlocks }: { unlocks: VaultOut['unlocks'] }) {
  return (
    <div className="space-y-2">
      <h3 className="text-sm font-medium">Unlock log</h3>
      {unlocks.length === 0 ? (
        <p className="text-sm text-muted-foreground">The vault has never been unlocked.</p>
      ) : (
        <ul aria-label="Unlock log" className="space-y-2">
          {unlocks.map((entry) => (
            <li key={entry.unlocked_at} className="rounded-md border px-3 py-2 text-sm">
              <p className="text-xs text-muted-foreground">
                {formatDateTime(entry.unlocked_at)} · period {formatSession(entry.period_start)} to {formatSession(entry.period_end)}
              </p>
              <p className="break-words whitespace-pre-wrap">{entry.reason}</p>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

/**
 * The hold-out period: its state, its dates and the log of unlocks.
 * Saving works like the other settings sections.
 */
export function VaultSection({ data }: { data: SettingsResponse }) {
  const queryClient = useQueryClient()
  const vaultQuery = useGetVault()
  const vault = vaultQuery.data?.status === 200 ? vaultQuery.data.data : null
  const update = useUpdateSettings()
  const [edits, setEdits] = useState<Edits>({})
  const [errors, setErrors] = useState<MappedProblem>(NO_ERRORS)
  const [saving, setSaving] = useState(false)
  const [unlocking, setUnlocking] = useState<VaultOut | null>(null)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setErrors(NO_ERRORS)
    setSaving(true)
    try {
      const latest = await getSettings()
      if (latest.status !== 200) {
        setErrors(mapProblem(latest.data, () => false))
        return
      }
      // An empty date goes out as null: both null lets the app choose the period.
      const changed = Object.fromEntries(Object.entries(edits).map(([name, value]) => [name, value || null]))
      const response = await update.mutateAsync({ data: { vault: { ...latest.data.vault, ...changed } } })
      if (response.status === 200) {
        queryClient.setQueryData(getGetSettingsQueryKey(), response)
        void queryClient.invalidateQueries({ queryKey: getGetSettingsQueryKey() })
        void queryClient.invalidateQueries({ queryKey: getGetVaultQueryKey() })
        setEdits({})
        toast.success('Vault saved')
      } else {
        setErrors(mapProblem(response.data, (path) => path === 'vault' || path === 'vault.start' || path === 'vault.end'))
      }
    } catch {
      setErrors({ fields: {}, form: ['The request failed. Your changes are not saved.'] })
    } finally {
      setSaving(false)
    }
  }

  const formMessages = [...(errors.fields.vault ? [errors.fields.vault] : []), ...errors.form]

  return (
    <Card role="region" aria-label="Vault">
      <CardHeader>
        <CardTitle>
          <h2>Vault</h2>
        </CardTitle>
        <CardDescription>A hold-out period that research may not look at, kept for a final test.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        {vault ? (
          <VaultStatus vault={vault} onUnlock={() => setUnlocking(vault)} />
        ) : vaultQuery.isPending ? (
          <Skeleton className="h-24 w-full" aria-label="Loading the vault" />
        ) : (
          <p role="alert" className="text-sm text-destructive">
            The vault state could not be loaded. Check that the API is running, then reload the page.
          </p>
        )}
        <form onSubmit={submit} noValidate>
          <fieldset disabled={saving} className="space-y-4">
            {FIELDS.map((field) => {
              const id = `settings-vault-${field.name}`
              const error = errors.fields[`vault.${field.name}`]
              return (
                <div key={field.name} className="space-y-1.5">
                  <Label htmlFor={id}>{field.label}</Label>
                  <Input
                    id={id}
                    type="date"
                    className="w-56"
                    value={edits[field.name] ?? data.vault[field.name] ?? ''}
                    aria-invalid={Boolean(error)}
                    aria-describedby={error ? `settings-vault-help ${id}-error` : 'settings-vault-help'}
                    onChange={(e) => setEdits((previous) => ({ ...previous, [field.name]: e.target.value }))}
                  />
                  {error && (
                    <p id={`${id}-error`} className="text-xs text-destructive">
                      {error}
                    </p>
                  )}
                </div>
              )
            })}
            <p id="settings-vault-help" className="text-xs text-muted-foreground">
              Leave both dates empty to let the app choose the period.{' '}
              {vault?.locked !== false
                ? 'While the vault is locked, the new period must contain the whole current one, also when the app chose it (as on a fresh install) and also when you leave the dates empty.'
                : 'The vault is unlocked, so any period is accepted. One that shares no day with an unlocked period is locked again.'}
            </p>
            {formMessages.length > 0 && (
              <div role="alert" className="text-sm text-destructive">
                {formMessages.map((message) => (
                  <p key={message}>{message}</p>
                ))}
              </div>
            )}
            <Button type="submit" disabled={saving || Object.keys(edits).length === 0}>
              {saving ? 'Saving…' : 'Save vault'}
            </Button>
          </fieldset>
        </form>
        {vault && <UnlockLog unlocks={vault.unlocks} />}
      </CardContent>
      {unlocking && <UnlockDialog vault={unlocking} onClose={() => setUnlocking(null)} />}
    </Card>
  )
}
