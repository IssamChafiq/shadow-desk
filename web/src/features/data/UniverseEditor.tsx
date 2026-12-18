import { useQueryClient } from '@tanstack/react-query'
import { type FormEvent, useState } from 'react'

import { getListUniversesQueryKey, useCreateUniverse } from '@/api/generated/endpoints/universes/universes'
import type { ProblemDetail, UniverseKind, UniverseOut } from '@/api/generated/model'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import { parseSymbols } from '@/lib/format'

type Field = 'name' | 'kind' | 'description' | 'symbols' | 'pairs' | 'selection_date'

interface UniverseEditorProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Universe to start from: the dialog then creates its next version. */
  base?: UniverseOut
  onCreated: (universe: UniverseOut) => void
}

/** Map RFC 9457 field errors (``loc = ["body", field, ...]``) onto form fields. */
function fieldErrors(problem: ProblemDetail): { fields: Partial<Record<Field, string>>; form?: string } {
  const fields: Partial<Record<Field, string>> = {}
  let form: string | undefined
  for (const error of problem.errors ?? []) {
    const field = error.loc[1]
    const message = error.msg.replace(/^Value error, /, '')
    if (typeof field === 'string' && field !== 'body') fields[field as Field] ??= message
    else form ??= message
  }
  if (!problem.errors?.length) form = problem.detail ?? problem.title
  return { fields, form }
}

export function UniverseEditor({ open, onOpenChange, base, onCreated }: UniverseEditorProps) {
  const queryClient = useQueryClient()
  const create = useCreateUniverse()
  const [name, setName] = useState(base?.name ?? '')
  const [kind, setKind] = useState<UniverseKind>(base?.kind ?? 'etf')
  const [description, setDescription] = useState(base?.description ?? '')
  const [symbols, setSymbols] = useState(base?.symbols.join(', ') ?? '')
  const [pairs, setPairs] = useState(base?.pairs.map(([a, b]) => `${a}/${b}`).join('\n') ?? '')
  const [selectionDate, setSelectionDate] = useState(base?.selection_date ?? '')
  const [errors, setErrors] = useState<{ fields: Partial<Record<Field, string>>; form?: string }>({ fields: {} })

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    const parsedPairs = pairs
      .split('\n')
      .map((line) => line.split(/[/,\s]+/).filter(Boolean).map((s) => s.toUpperCase()))
      .filter((p) => p.length > 0)
    if (parsedPairs.some((p) => p.length !== 2)) {
      setErrors({ fields: { pairs: 'Write one pair per line, like KO/PEP.' } })
      return
    }
    const response = await create.mutateAsync({
      data: {
        name: name.trim(),
        kind,
        description,
        symbols: parseSymbols(symbols),
        pairs: parsedPairs as [string, string][],
        selection_date: selectionDate || null,
      },
    })
    if (response.status === 201) {
      await queryClient.invalidateQueries({ queryKey: getListUniversesQueryKey() })
      setErrors({ fields: {} })
      onCreated(response.data)
      onOpenChange(false)
    } else {
      setErrors(fieldErrors(response.data))
    }
  }

  const error = (field: Field) =>
    errors.fields[field] ? (
      <p id={`${field}-error`} className="text-xs text-destructive">
        {errors.fields[field]}
      </p>
    ) : null

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <form onSubmit={submit} className="space-y-4" noValidate>
          <DialogHeader>
            <DialogTitle>{base ? `New version of ${base.name}` : 'New universe'}</DialogTitle>
            <DialogDescription>
              Versions are immutable: saving creates {base ? `version ${base.version + 1}` : 'version 1'}, and runs keep
              pointing at the version they used.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-1.5">
            <Label htmlFor="universe-name">Name</Label>
            <Input
              id="universe-name"
              value={name}
              disabled={Boolean(base)}
              onChange={(e) => setName(e.target.value)}
              placeholder="my_universe"
              aria-invalid={Boolean(errors.fields.name)}
            />
            {error('name')}
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1.5">
              <Label htmlFor="universe-kind">Kind</Label>
              <Select value={kind} onValueChange={(v) => setKind(v as UniverseKind)}>
                <SelectTrigger id="universe-kind" className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="etf">ETFs</SelectItem>
                  <SelectItem value="stock">Stocks</SelectItem>
                  <SelectItem value="mixed">Mixed</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="universe-selection">Selection date</Label>
              <Input
                id="universe-selection"
                type="date"
                value={selectionDate}
                onChange={(e) => setSelectionDate(e.target.value)}
              />
              {error('selection_date')}
            </div>
          </div>
          {kind !== 'etf' && (
            <p className="text-xs text-amber-600 dark:text-amber-400">
              Universes with individual stocks are built from today's survivors: backtests on them are biased upwards.
              A selection date is required.
            </p>
          )}
          <div className="space-y-1.5">
            <Label htmlFor="universe-symbols">Symbols</Label>
            <Textarea
              id="universe-symbols"
              value={symbols}
              onChange={(e) => setSymbols(e.target.value)}
              placeholder="SPY, QQQ, TLT"
              rows={3}
              aria-invalid={Boolean(errors.fields.symbols)}
            />
            {error('symbols')}
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="universe-pairs">Pairs (optional, one per line)</Label>
            <Textarea
              id="universe-pairs"
              value={pairs}
              onChange={(e) => setPairs(e.target.value)}
              placeholder="KO/PEP"
              rows={2}
            />
            {error('pairs')}
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="universe-description">Description</Label>
            <Input id="universe-description" value={description} onChange={(e) => setDescription(e.target.value)} />
            {error('description')}
          </div>
          {errors.form && (
            <p role="alert" className="text-sm text-destructive">
              {errors.form}
            </p>
          )}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={create.isPending}>
              {create.isPending ? 'Saving…' : 'Save version'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
