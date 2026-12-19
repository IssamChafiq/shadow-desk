import { ArrowDown, ArrowUp, Plus, X } from 'lucide-react'
import { useMemo, useState } from 'react'
import { type FieldArrayWithId, useFieldArray, useFormContext, useWatch } from 'react-hook-form'

import type { OverlayOut } from '@/api/generated/model'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import type { LabValues } from '@/features/lab/labForm'
import { STAGE_LABEL, insertionIndex, overlayOrderProblem } from '@/features/lab/overlayOrder'
import { SchemaFields } from '@/lib/schemaForm/SchemaFields'
import { type JsonSchema, fieldSpecs } from '@/lib/schemaForm/schema'

interface OverlayBuilderProps {
  catalog: OverlayOut[]
}

/**
 * The overlay stack: add, reorder (up/down buttons, keyboard accessible) and
 * parameterise overlays. Order matters inside a stage, e.g. caps after the vol target.
 */
export function OverlayBuilder({ catalog }: OverlayBuilderProps) {
  const { control } = useFormContext<LabValues>()
  const { fields, insert, move, remove } = useFieldArray({ control, name: 'overlays', keyName: 'key' })
  const chosen = useWatch({ control, name: 'overlays' })
  const [adding, setAdding] = useState('')
  const problem = overlayOrderProblem(chosen, catalog)

  const add = (id: string) => {
    const meta = catalog.find((c) => c.id === id)
    if (!meta) return
    insert(insertionIndex(chosen, catalog, meta.stage), { id, params: { ...meta.default_params } })
    setAdding('')
  }

  return (
    <div className="grid gap-3">
      {fields.length === 0 && <p className="text-sm text-muted-foreground">No overlay: the strategy's targets go to the engine unchanged.</p>}
      <ol className="grid gap-2" aria-label="Overlay stack">
        {fields.map((field, i) => (
          <OverlayRow
            key={field.key}
            field={field}
            index={i}
            meta={catalog.find((c) => c.id === field.id)}
            first={i === 0}
            last={i === fields.length - 1}
            onUp={() => move(i, i - 1)}
            onDown={() => move(i, i + 1)}
            onRemove={() => remove(i)}
          />
        ))}
      </ol>
      {problem && (
        <p role="alert" className="text-xs text-destructive">
          {problem}
        </p>
      )}
      <div className="flex items-end gap-2">
        <div className="grid gap-1.5">
          <Label htmlFor="add-overlay">Add an overlay</Label>
          <Select value={adding} onValueChange={add}>
            <SelectTrigger id="add-overlay" className="w-72">
              <SelectValue placeholder="Pick an overlay" />
            </SelectTrigger>
            <SelectContent>
              {catalog.map((o) => (
                <SelectItem key={o.id} value={o.id} disabled={o.stage === 'combine' && chosen.some((c) => c.id === o.id)}>
                  {o.name} · {STAGE_LABEL[o.stage]}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <Plus className="mb-2.5 size-4 text-muted-foreground" aria-hidden />
      </div>
    </div>
  )
}

interface OverlayRowProps {
  field: FieldArrayWithId<LabValues, 'overlays', 'key'>
  index: number
  meta: OverlayOut | undefined
  first: boolean
  last: boolean
  onUp: () => void
  onDown: () => void
  onRemove: () => void
}

function OverlayRow({ field, index, meta, first, last, onUp, onDown, onRemove }: OverlayRowProps) {
  const specs = useMemo(() => (meta ? fieldSpecs(meta.params_schema as JsonSchema).filter((s) => s.kind !== 'unsupported') : []), [meta])
  const name = meta?.name ?? field.id
  return (
    <li className="rounded-md border px-3 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-xs text-muted-foreground">{index + 1}.</span>
        <span className="font-medium">{name}</span>
        {meta && <Badge variant="outline">{STAGE_LABEL[meta.stage]}</Badge>}
        {meta?.path_dependent && (
          <Badge variant="secondary" title="Depends on its own past decisions: small changes early can change later results.">
            path-dependent
          </Badge>
        )}
        <span className="ml-auto flex gap-1">
          <Button type="button" variant="ghost" size="icon" aria-label={`Move ${name} up`} disabled={first} onClick={onUp}>
            <ArrowUp className="size-4" aria-hidden />
          </Button>
          <Button type="button" variant="ghost" size="icon" aria-label={`Move ${name} down`} disabled={last} onClick={onDown}>
            <ArrowDown className="size-4" aria-hidden />
          </Button>
          <Button type="button" variant="ghost" size="icon" aria-label={`Remove ${name}`} onClick={onRemove}>
            <X className="size-4" aria-hidden />
          </Button>
        </span>
      </div>
      {meta && <p className="mt-1 text-xs text-muted-foreground">{meta.summary}</p>}
      {specs.length > 0 && (
        <details className="mt-2 text-sm">
          <summary className="cursor-pointer text-xs font-medium">Parameters</summary>
          <div className="mt-2">
            <SchemaFields specs={specs} prefix={`overlays.${index}.params`} />
          </div>
        </details>
      )}
    </li>
  )
}
