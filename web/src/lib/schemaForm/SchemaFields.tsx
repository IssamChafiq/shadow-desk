import type { ReactNode } from 'react'
import { Controller, type FieldValues, get, useFormContext } from 'react-hook-form'

import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { type FieldSpec, boundsText } from '@/lib/schemaForm/schema'

interface SchemaFieldsProps {
  specs: FieldSpec[]
  /** Path of the object in the form values: "params" or "execution". */
  prefix: string
  /** Labels for enum values; the raw value is shown when missing. */
  optionLabels?: Record<string, string>
}

/** Inputs generated from a JSON Schema, wired to the enclosing react-hook-form form. */
export function SchemaFields({ specs, prefix, optionLabels = {} }: SchemaFieldsProps) {
  const { register, control, formState } = useFormContext<FieldValues>()
  if (specs.length === 0) return <p className="text-sm text-muted-foreground">This strategy has no parameters.</p>
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      {specs.map((spec) => {
        const path = `${prefix}.${spec.name}`
        const id = `field-${prefix}-${spec.name}`
        const error = (get(formState.errors, path) as { message?: string } | undefined)?.message
        const bounds = boundsText(spec)
        const help = [spec.description, bounds && `Range ${bounds}`].filter(Boolean).join(' · ')
        const describedBy = `${id}-help`
        let input: ReactNode
        switch (spec.kind) {
          case 'integer':
          case 'number':
            input = (
              <Input
                id={id}
                type="number"
                inputMode="decimal"
                step={spec.kind === 'integer' ? 1 : 'any'}
                className="font-mono tabular-nums"
                aria-invalid={error ? true : undefined}
                aria-describedby={describedBy}
                {...register(path, { valueAsNumber: true })}
              />
            )
            break
          case 'boolean':
            input = (
              <input
                id={id}
                type="checkbox"
                className="size-4 accent-primary"
                aria-describedby={describedBy}
                {...register(path)}
              />
            )
            break
          case 'enum':
            input = (
              <Controller
                control={control}
                name={path}
                render={({ field }) => (
                  <Select value={String(field.value ?? '')} onValueChange={field.onChange}>
                    <SelectTrigger id={id} aria-describedby={describedBy} className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {spec.options.map((o) => (
                        <SelectItem key={o} value={o}>
                          {optionLabels[o] ?? o}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                )}
              />
            )
            break
          case 'string':
            input = <Input id={id} aria-describedby={describedBy} aria-invalid={error ? true : undefined} {...register(path)} />
            break
          default:
            input = (
              <p id={id} className="rounded-md border border-dashed p-2 text-xs text-muted-foreground">
                This parameter's type cannot be edited here yet; its default is used.
              </p>
            )
        }
        return (
          <div key={spec.name} className={spec.kind === 'boolean' ? 'flex items-start gap-2 self-center' : 'grid gap-1.5'}>
            {spec.kind === 'boolean' && input}
            <div className="grid gap-1">
              <Label htmlFor={id}>{spec.label}</Label>
              {spec.kind !== 'boolean' && input}
              <p id={describedBy} className="text-xs text-muted-foreground">
                {help}
              </p>
              {error && (
                <p role="alert" className="text-xs text-destructive">
                  {error}
                </p>
              )}
            </div>
          </div>
        )
      })}
    </div>
  )
}
