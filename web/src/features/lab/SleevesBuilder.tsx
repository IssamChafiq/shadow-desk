import { Plus, X } from 'lucide-react'
import { useMemo } from 'react'
import { get, useFieldArray, useFormContext, useWatch } from 'react-hook-form'

import type { StrategyOut, UniverseOut } from '@/api/generated/model'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import type { LabValues, SleeveValues } from '@/features/lab/labForm'
import { SchemaFields } from '@/lib/schemaForm/SchemaFields'
import { type JsonSchema, fieldSpecs } from '@/lib/schemaForm/schema'

export const MAX_SLEEVES = 6

interface SleevesBuilderProps {
  strategies: StrategyOut[]
  universes: UniverseOut[]
}

/** The strategies of a stack, each on its own universe or symbols, with its own parameters. */
export function SleevesBuilder({ strategies, universes }: SleevesBuilderProps) {
  const { control } = useFormContext<LabValues>()
  const { fields, append, remove } = useFieldArray({ control, name: 'sleeves' })

  const add = () => {
    const s = strategies[0]!
    const universe = universes.find((u) => u.name === s.default_universe)?.name ?? universes[0]?.name ?? ''
    append({ strategy: s.id, params: { ...s.default_params }, target: 'universe', universe, universe_version: null, symbols: '' })
  }

  return (
    <div className="grid gap-3">
      <ol className="grid gap-2" aria-label="Sleeves">
        {fields.map((field, i) => (
          <SleeveRow key={field.id} index={i} strategies={strategies} universes={universes} onRemove={() => remove(i)} />
        ))}
      </ol>
      <div>
        <Button type="button" variant="outline" size="sm" onClick={add} disabled={fields.length >= MAX_SLEEVES}>
          <Plus className="size-4" aria-hidden /> Add a sleeve
        </Button>
        <span className="ml-2 text-xs text-muted-foreground">Up to {MAX_SLEEVES}. Several sleeves are combined by the ensemble (equal risk unless you add one).</span>
      </div>
    </div>
  )
}

interface SleeveRowProps {
  index: number
  strategies: StrategyOut[]
  universes: UniverseOut[]
  onRemove: () => void
}

function SleeveRow({ index, strategies, universes, onRemove }: SleeveRowProps) {
  const { control, setValue, register, formState } = useFormContext<LabValues>()
  const sleeve = useWatch({ control, name: `sleeves.${index}` }) as SleeveValues
  const strategy = strategies.find((s) => s.id === sleeve.strategy) ?? strategies[0]!
  const specs = useMemo(() => fieldSpecs(strategy.params_schema as JsonSchema).filter((s) => s.kind !== 'unsupported'), [strategy])
  const error = (name: string) => (get(formState.errors, `sleeves.${index}.${name}`) as { message?: string } | undefined)?.message
  const label = `Sleeve ${index + 1}`

  return (
    <li className="grid gap-3 rounded-md border px-3 py-3">
      <div className="flex flex-wrap items-end gap-3">
        <div className="grid gap-1.5">
          <Label htmlFor={`sleeve-${index}-strategy`}>{label} strategy</Label>
          <Select
            value={sleeve.strategy}
            onValueChange={(id) => {
              const next = strategies.find((s) => s.id === id)
              if (!next) return
              setValue(`sleeves.${index}.strategy`, id, { shouldDirty: true })
              setValue(`sleeves.${index}.params`, { ...next.default_params }, { shouldDirty: true })
            }}
          >
            <SelectTrigger id={`sleeve-${index}-strategy`} className="w-60">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {strategies.map((s) => (
                <SelectItem key={s.id} value={s.id}>
                  {s.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        {sleeve.target === 'universe' ? (
          <div className="grid gap-1.5">
            <Label htmlFor={`sleeve-${index}-universe`}>{label} universe</Label>
            <Select
              value={sleeve.universe}
              onValueChange={(v) => {
                setValue(`sleeves.${index}.universe`, v, { shouldDirty: true })
                setValue(`sleeves.${index}.universe_version`, null)
              }}
            >
              <SelectTrigger id={`sleeve-${index}-universe`} className="w-60" aria-invalid={error('universe') ? true : undefined}>
                <SelectValue placeholder="Pick a universe" />
              </SelectTrigger>
              <SelectContent>
                {universes.map((u) => (
                  <SelectItem key={u.name} value={u.name}>
                    {u.name} · {u.symbols.length}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        ) : (
          <div className="grid gap-1.5">
            <Label htmlFor={`sleeve-${index}-symbols`}>{label} symbols</Label>
            <Textarea id={`sleeve-${index}-symbols`} rows={1} className="w-60 font-mono" placeholder="SPY, TLT" {...register(`sleeves.${index}.symbols`)} />
          </div>
        )}
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={() => setValue(`sleeves.${index}.target`, sleeve.target === 'universe' ? 'symbols' : 'universe', { shouldDirty: true })}
        >
          {sleeve.target === 'universe' ? 'Use a symbol list' : 'Use a universe'}
        </Button>
        <Button type="button" variant="ghost" size="icon" className="ml-auto" aria-label={`Remove ${label}`} onClick={onRemove}>
          <X className="size-4" aria-hidden />
        </Button>
      </div>
      {(error('universe') ?? error('symbols')) && (
        <p role="alert" className="text-xs text-destructive">
          {error('universe') ?? error('symbols')}
        </p>
      )}
      <p className="text-xs text-muted-foreground">{strategy.summary}</p>
      <details className="text-sm">
        <summary className="cursor-pointer text-xs font-medium">{label} parameters</summary>
        <div className="mt-2">
          <SchemaFields specs={specs} prefix={`sleeves.${index}.params`} />
        </div>
      </details>
    </li>
  )
}
