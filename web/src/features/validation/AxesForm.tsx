import { Plus, X } from 'lucide-react'
import { useId } from 'react'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectGroup, SelectItem, SelectLabel, SelectTrigger, SelectValue } from '@/components/ui/select'
import { type AxisDraft, type AxisOption, draftValues, emptyDraft, formatAxisValue, isNumeric } from '@/features/validation/axes'
import { boundsText } from '@/lib/schemaForm/schema'

interface AxesFormProps {
  options: AxisOption[]
  drafts: AxisDraft[]
  onChange: (drafts: AxisDraft[]) => void
  maxAxes: number
  /** Server messages by axis index. */
  errors?: Record<number, string>
}

/** The parameters a study varies, each with the values to try (controlled). */
export function AxesForm({ options, drafts, onChange, maxAxes, errors = {} }: AxesFormProps) {
  if (options.length === 0) return <p className="text-sm text-muted-foreground">This run has no parameters that can be varied.</p>
  const full = drafts.length >= Math.min(maxAxes, options.length)
  return (
    <div className="grid gap-3">
      {drafts.map((draft, i) => (
        <AxisRow
          key={draft.id}
          number={i + 1}
          draft={draft}
          options={options}
          taken={new Set(drafts.filter((d) => d.id !== draft.id).map((d) => d.path))}
          serverError={errors[i]}
          onChange={(next) => onChange(drafts.map((d) => (d.id === draft.id ? next : d)))}
          onRemove={() => onChange(drafts.filter((d) => d.id !== draft.id))}
        />
      ))}
      <div>
        <Button type="button" variant="outline" size="sm" disabled={full} onClick={() => onChange([...drafts, emptyDraft()])}>
          <Plus className="size-4" aria-hidden /> Add a parameter
        </Button>
        <span className="ml-2 text-xs text-muted-foreground">Up to {maxAxes}.</span>
      </div>
    </div>
  )
}

interface AxisRowProps {
  number: number
  draft: AxisDraft
  options: AxisOption[]
  taken: Set<string>
  serverError: string | undefined
  onChange: (draft: AxisDraft) => void
  onRemove: () => void
}

function AxisRow({ number, draft, options, taken, serverError, onChange, onRemove }: AxisRowProps) {
  const id = useId()
  const option = options.find((o) => o.path === draft.path)
  const result = option ? draftValues(draft, option) : null
  // An untouched axis is not an error yet.
  const touched = draft.mode === 'list' ? draft.list !== '' : [draft.from, draft.to, draft.step].every((t) => t !== '')
  const messages = [touched ? result?.error : null, serverError].filter((m): m is string => Boolean(m))
  const invalid = messages.length > 0
  const described: ValueInputsProps['described'] = {
    'aria-invalid': invalid ? true : undefined,
    'aria-describedby': [option && `${id}-help`, invalid && `${id}-error`].filter(Boolean).join(' ') || undefined,
  }
  const groups = [...new Set(options.map((o) => o.group))]

  return (
    <fieldset className="grid gap-3 rounded-md border px-3 py-3">
      <legend className="px-1 text-xs font-medium">Axis {number}</legend>
      <div className="flex flex-wrap items-end gap-3">
        <div className="grid gap-1.5">
          <Label htmlFor={`${id}-path`}>Parameter {number}</Label>
          <Select value={option ? draft.path : ''} onValueChange={(path) => onChange({ ...draft, path, mode: 'list', list: '', from: '', to: '', step: '' })}>
            <SelectTrigger id={`${id}-path`} className="w-72" {...described}>
              <SelectValue placeholder="Pick a parameter" />
            </SelectTrigger>
            <SelectContent>
              {groups.map((group) => (
                <SelectGroup key={group}>
                  <SelectLabel>{group}</SelectLabel>
                  {options
                    .filter((o) => o.group === group)
                    .map((o) => (
                      <SelectItem key={o.path} value={o.path} disabled={taken.has(o.path)}>
                        {o.label}
                      </SelectItem>
                    ))}
                </SelectGroup>
              ))}
            </SelectContent>
          </Select>
        </div>
        {option && isNumeric(option.spec) && (
          <div role="group" aria-label={`Value input of axis ${number}`} className="flex gap-1">
            {(['list', 'range'] as const).map((mode) => (
              <Button key={mode} type="button" size="sm" variant={draft.mode === mode ? 'secondary' : 'ghost'} aria-pressed={draft.mode === mode} onClick={() => onChange({ ...draft, mode })}>
                {mode === 'list' ? 'List' : 'Range'}
              </Button>
            ))}
          </div>
        )}
        <Button type="button" variant="ghost" size="icon" className="ml-auto" aria-label={`Remove axis ${number}`} onClick={onRemove}>
          <X className="size-4" aria-hidden />
        </Button>
      </div>
      {option && <ValueInputs id={id} number={number} draft={draft} option={option} described={described} onChange={onChange} />}
      {option && (
        <p id={`${id}-help`} className="text-xs text-muted-foreground">
          {[option.spec.description, `Current value ${formatAxisValue(option.current)}`, boundsText(option.spec) && `Range ${boundsText(option.spec)}`].filter(Boolean).join(' · ')}
        </p>
      )}
      {result && !result.error && (
        <p className="num text-xs">
          {result.values.length} {result.values.length === 1 ? 'value' : 'values'}: {result.values.map(formatAxisValue).join(' · ')}
        </p>
      )}
      {invalid && (
        <div id={`${id}-error`} role="alert" className="text-xs text-destructive">
          {messages.map((m) => (
            <p key={m}>{m}</p>
          ))}
        </div>
      )}
    </fieldset>
  )
}

interface ValueInputsProps {
  id: string
  number: number
  draft: AxisDraft
  option: AxisOption
  described: { 'aria-invalid': true | undefined; 'aria-describedby': string | undefined }
  onChange: (draft: AxisDraft) => void
}

function ValueInputs({ id, number, draft, option, described, onChange }: ValueInputsProps) {
  const { spec } = option
  if (spec.kind === 'boolean' || spec.kind === 'enum') {
    const choices = spec.kind === 'boolean' ? ['true', 'false'] : spec.options
    const chosen = draft.list.split(',').filter(Boolean)
    return (
      <div role="group" aria-label={`Values of axis ${number}`} className="flex flex-wrap gap-4">
        {choices.map((choice) => (
          <label key={choice} className="flex items-center gap-1.5 text-sm">
            <input
              type="checkbox"
              className="size-4 accent-primary"
              checked={chosen.includes(choice)}
              {...described}
              onChange={(e) => onChange({ ...draft, mode: 'list', list: choices.filter((c) => (c === choice ? e.target.checked : chosen.includes(c))).join(',') })}
            />
            {choice}
          </label>
        ))}
      </div>
    )
  }
  const input = (key: 'list' | 'from' | 'to' | 'step', label: string, className: string, placeholder?: string) => (
    <div className="grid gap-1.5">
      <Label htmlFor={`${id}-${key}`}>{label}</Label>
      <Input
        id={`${id}-${key}`}
        className={`num ${className}`}
        inputMode={isNumeric(spec) && key !== 'list' ? 'decimal' : 'text'}
        placeholder={placeholder}
        value={draft[key]}
        {...described}
        onChange={(e) => onChange({ ...draft, [key]: e.target.value })}
      />
    </div>
  )
  return draft.mode === 'range' && isNumeric(spec) ? (
    <div className="flex flex-wrap gap-3">
      {input('from', `From (axis ${number})`, 'w-28')}
      {input('to', `To (axis ${number})`, 'w-28')}
      {input('step', `Step (axis ${number})`, 'w-28')}
    </div>
  ) : (
    input('list', `Values of axis ${number}, comma-separated`, 'w-full max-w-md', isNumeric(spec) ? '10, 20, 50' : undefined)
  )
}
