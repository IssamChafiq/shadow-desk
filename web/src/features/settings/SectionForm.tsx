import { useQueryClient } from '@tanstack/react-query'
import { type FormEvent, type ReactNode, useState } from 'react'
import { toast } from 'sonner'

import { getGetSettingsQueryKey, getSettings, useUpdateSettings } from '@/api/generated/endpoints/settings/settings'
import type { SettingsResponse, SettingsUpdate } from '@/api/generated/model'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { type MappedProblem, mapProblem } from '@/lib/schemaForm/problems'

export interface SettingsField {
  name: string
  label: string
  kind: 'number' | 'time' | 'text' | 'checkbox'
  unit?: string
}

const SOURCE_LABELS = { default: 'Default', file: 'File', override: 'Override' } as const
const NO_ERRORS: MappedProblem = { fields: {}, form: [] }

type Value = string | number | boolean

interface SectionFormProps {
  section: keyof SettingsUpdate
  title: string
  description: string
  fields: SettingsField[]
  data: SettingsResponse
  children?: ReactNode
}

/** A blank number goes out as null, so the API rejects it instead of it silently becoming 0. */
function toJson(field: SettingsField, value: string | boolean): Value {
  if (field.kind !== 'number') return value
  return String(value).trim() === '' ? Number.NaN : Number(value)
}

/**
 * One settings section. PUT replaces a whole section, so a save sends every
 * value of it: the fields edited here on top of what the server holds right now,
 * which keeps changes made elsewhere since the page loaded.
 */
export function SectionForm({ section, title, description, fields, data, children }: SectionFormProps) {
  const queryClient = useQueryClient()
  const update = useUpdateSettings()
  const [edits, setEdits] = useState<Record<string, string | boolean>>({})
  const [errors, setErrors] = useState<MappedProblem>(NO_ERRORS)
  const [saving, setSaving] = useState(false)
  const values = { ...data[section] } as Record<string, Value>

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
      const changed = Object.fromEntries(
        Object.entries(edits).map(([name, value]) => [name, toJson(fields.find((f) => f.name === name)!, value)]),
      )
      const response = await update.mutateAsync({
        data: { [section]: { ...latest.data[section], ...changed } } as SettingsUpdate,
      })
      if (response.status === 200) {
        queryClient.setQueryData(getGetSettingsQueryKey(), response)
        setEdits({})
        toast.success(`${title} saved`)
      } else {
        setErrors(mapProblem(response.data, (path) => fields.some((f) => path === `${section}.${f.name}`)))
      }
    } catch {
      setErrors({ fields: {}, form: ['The request failed. Your changes are not saved.'] })
    } finally {
      setSaving(false)
    }
  }

  return (
    <Card role="region" aria-label={title}>
      <CardHeader>
        <CardTitle>
          <h2>{title}</h2>
        </CardTitle>
        <CardDescription>{description}</CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} noValidate>
          <fieldset disabled={saving} className="space-y-4">
            {children}
            {fields.map((field) => {
              const path = `${section}.${field.name}`
              const id = `settings-${path}`
              const error = errors.fields[path]
              const source = data.sources[path]
              const value = edits[field.name] ?? values[field.name]
              const common = {
                id,
                'aria-invalid': Boolean(error),
                'aria-describedby': [field.unit && `${id}-unit`, `${id}-source`, error && `${id}-error`]
                  .filter(Boolean)
                  .join(' '),
              }
              const edit = (next: string | boolean) => setEdits((previous) => ({ ...previous, [field.name]: next }))
              return (
                <div key={field.name} className="space-y-1.5">
                  <div className="flex items-center gap-2">
                    {field.kind === 'checkbox' && (
                      <input
                        {...common}
                        type="checkbox"
                        className="size-4 accent-primary"
                        checked={Boolean(value)}
                        onChange={(e) => edit(e.target.checked)}
                      />
                    )}
                    <Label htmlFor={id}>{field.label}</Label>
                    <Badge id={`${id}-source`} variant="outline" title="Where the saved value comes from">
                      {source && SOURCE_LABELS[source]}
                    </Badge>
                  </div>
                  {field.kind !== 'checkbox' && (
                    <Input
                      {...common}
                      type={field.kind}
                      step={field.kind === 'number' ? 'any' : undefined}
                      className="w-56"
                      value={String(value)}
                      onChange={(e) => edit(e.target.value)}
                    />
                  )}
                  {field.unit && (
                    <p id={`${id}-unit`} className="text-xs text-muted-foreground">
                      {field.unit}
                    </p>
                  )}
                  {error && (
                    <p id={`${id}-error`} className="text-xs text-destructive">
                      {error}
                    </p>
                  )}
                </div>
              )
            })}
            {errors.form.length > 0 && (
              <div role="alert" className="text-sm text-destructive">
                {errors.form.map((message) => (
                  <p key={message}>{message}</p>
                ))}
              </div>
            )}
            <Button type="submit" disabled={saving || Object.keys(edits).length === 0}>
              {saving ? 'Saving…' : `Save ${title.toLowerCase()}`}
            </Button>
          </fieldset>
        </form>
      </CardContent>
    </Card>
  )
}
