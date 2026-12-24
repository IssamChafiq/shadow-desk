import { Play } from 'lucide-react'
import { type FormEvent, type ReactNode, useState } from 'react'

import { useCreateWalkForward } from '@/api/generated/endpoints/walkforward/walkforward'
import type { ParamAxis, RunDetail, WalkForwardRequest, WalkForwardRequestObjective } from '@/api/generated/model'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { useBaseRun } from '@/features/sweeps/useBaseRun'
import { AxesForm } from '@/features/validation/AxesForm'
import { type AxisOption, draftValues, emptyDraft, gridSize, pointCount, splitAxisErrors } from '@/features/validation/axes'
import { TrialCountSentence } from '@/features/validation/TrialCountSentence'
import { formatInteger } from '@/lib/format'

interface WalkForwardFormProps {
  runId: string
  onSubmitted: (studyId: string) => void
}

/** Which parameters to tune from a stored run, and how the windows move over its history. */
export function WalkForwardForm({ runId, onSubmitted }: WalkForwardFormProps) {
  const { run, options, ready, notFound, failed } = useBaseRun(runId)
  // The run picker already says that the run does not exist.
  if (notFound) return null
  if (ready) return <Fields key={run!.run_id} run={run!} options={options} onSubmitted={onSubmitted} />
  if (failed)
    return (
      <p role="alert" className="text-sm text-destructive">
        The settings of the base run could not be loaded.
      </p>
    )
  return <Skeleton className="h-32 w-full" aria-label="Loading the base run" />
}

type ServerErrors = ReturnType<typeof splitAxisErrors>

const NO_ERRORS: ServerErrors = { axes: {}, fields: {}, form: [] }
const INPUTS = new Set(['start', 'end', 'in_sample_years', 'out_of_sample_years', 'anchored', 'objective', 'max_points', 'seed'])

const whole = (text: string, min: number, max: number) => {
  const value = Number(text)
  return Number.isInteger(value) && value >= min && value <= max
}

/** A labelled control with the server's refusal of it, if any. */
function Field({ name, label, error, children }: { name: string; label: string; error: string | undefined; children: (control: ControlProps) => ReactNode }) {
  const id = `walk-forward-${name}`
  return (
    <div className="grid content-start gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      {children({ id, 'aria-invalid': error ? true : undefined, 'aria-describedby': error ? `${id}-error` : undefined })}
      {error && (
        <p id={`${id}-error`} role="alert" className="max-w-xs text-xs text-destructive">
          {error}
        </p>
      )}
    </div>
  )
}

interface ControlProps {
  id: string
  'aria-invalid': true | undefined
  'aria-describedby': string | undefined
}

function Fields({ run, options, onSubmitted }: { run: RunDetail; options: AxisOption[]; onSubmitted: (studyId: string) => void }) {
  const create = useCreateWalkForward()
  const [form, setForm] = useState(() => ({
    drafts: [emptyDraft()],
    inSample: '3',
    outOfSample: '1',
    window: 'rolling',
    objective: 'sharpe' as WalkForwardRequestObjective,
    maxPoints: '50',
    seed: '0',
    start: run.config.start,
    end: run.config.end,
  }))
  const [errors, setErrors] = useState<ServerErrors>(NO_ERRORS)
  // A server refusal is about what was sent: any change makes it stale.
  const update = (patch: Partial<typeof form>) => {
    setForm((now) => ({ ...now, ...patch }))
    setErrors(NO_ERRORS)
  }

  const parsed = form.drafts.map((draft) => {
    const option = options.find((o) => o.path === draft.path)
    const result = option ? draftValues(draft, option) : null
    return result && !result.error ? { path: draft.path, values: result.values } : null
  })
  const axes = parsed.filter((a): a is ParamAxis => a !== null)
  const complete = axes.length > 0 && axes.length === form.drafts.length
  const maxPoints = Number(form.maxPoints)
  const maxValid = whole(form.maxPoints, 2, 100)
  const points = complete && maxValid ? pointCount(axes, 'random', maxPoints) : 0
  // The seed only matters when the grid does not fit and sets are drawn from it.
  const drawing = points > 0 && gridSize(axes) > maxPoints
  const seed = Number(form.seed)

  let blocked: string | null = null
  if (!whole(form.inSample, 1, 10)) blocked = 'In-sample years must be a whole number from 1 to 10.'
  else if (!whole(form.outOfSample, 1, 3)) blocked = 'Out-of-sample years must be a whole number from 1 to 3.'
  else if (!maxValid) blocked = 'Max parameter sets must be a whole number from 2 to 100.'
  else if (drawing && (form.seed.trim() === '' || !Number.isSafeInteger(seed))) blocked = 'The seed must be a whole number.'
  const ready = complete && blocked === null && !create.isPending

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!ready) return
    setErrors(NO_ERRORS)
    const data: WalkForwardRequest = {
      run_id: run.run_id,
      axes,
      anchored: form.window === 'anchored',
      in_sample_years: Number(form.inSample),
      out_of_sample_years: Number(form.outOfSample),
      objective: form.objective,
      max_points: maxPoints,
      ...(drawing && { seed }),
      ...(form.start && form.start !== run.config.start && { start: form.start }),
      ...(form.end && form.end !== run.config.end && { end: form.end }),
    }
    try {
      const response = await create.mutateAsync({ data })
      if (response.status === 202) onSubmitted(response.data.study_id)
      else if (response.status === 422) setErrors(splitAxisErrors(response.data, (path) => INPUTS.has(path)))
      else setErrors({ ...NO_ERRORS, form: [response.data.detail ?? response.data.title ?? 'The request failed.'] })
    } catch {
      setErrors({ ...NO_ERRORS, form: ['The API could not be reached. Is it running?'] })
    }
  }

  const input = (key: 'inSample' | 'outOfSample' | 'maxPoints' | 'seed' | 'start' | 'end', name: string, label: string) => (
    <Field name={name} label={label} error={errors.fields[name]}>
      {(control) => (
        <Input
          {...control}
          {...(name === 'start' || name === 'end' ? { type: 'date' } : { className: 'num w-28', inputMode: 'numeric' as const })}
          value={form[key]}
          onChange={(e) => update({ [key]: e.target.value })}
        />
      )}
    </Field>
  )
  const select = (key: 'window' | 'objective', name: string, label: string, choices: [string, string][]) => (
    <Field name={name} label={label} error={errors.fields[name]}>
      {(control) => (
        <Select value={form[key]} onValueChange={(value) => update({ [key]: value })}>
          <SelectTrigger {...control} className="w-40">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {choices.map(([value, text]) => (
              <SelectItem key={value} value={value}>
                {text}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )}
    </Field>
  )

  return (
    <form aria-label="New walk-forward" noValidate onSubmit={(e) => void submit(e)} className="grid gap-4">
      <p className="max-w-2xl text-sm text-muted-foreground">
        Parameters are chosen on past data only, then judged on the period that follows. A rolling window tunes on the latest in-sample years
        and moves forward; an anchored one always tunes from the first session, so its in-sample period grows.
      </p>
      <AxesForm options={options} drafts={form.drafts} onChange={(drafts) => update({ drafts })} maxAxes={3} errors={errors.axes} />
      <div className="flex flex-wrap items-start gap-3">
        {input('inSample', 'in_sample_years', 'In-sample years')}
        {input('outOfSample', 'out_of_sample_years', 'Out-of-sample years')}
        {select('window', 'anchored', 'Window type', [
          ['rolling', 'Rolling'],
          ['anchored', 'Anchored'],
        ])}
        {select('objective', 'objective', 'Objective', [
          ['sharpe', 'Sharpe'],
          ['calmar', 'Calmar'],
        ])}
        {input('maxPoints', 'max_points', 'Max parameter sets')}
        {drawing && input('seed', 'seed', 'Seed')}
        {input('start', 'start', 'Start')}
        {input('end', 'end', 'End')}
      </div>
      <div className="grid gap-1">
        {points > 0 && (
          <p className="num text-sm">
            {formatInteger(points)} parameter {points === 1 ? 'set' : 'sets'}
            {drawing && ` drawn from ${formatInteger(gridSize(axes))} combinations`}
          </p>
        )}
        {blocked && (
          <p role="alert" className="text-sm text-destructive">
            {blocked}
          </p>
        )}
        <TrialCountSentence points={points} family={run.trials.family} />
      </div>
      {errors.form.length > 0 && (
        <div role="alert" className="text-sm text-destructive">
          {errors.form.map((message) => (
            <p key={message}>{message}</p>
          ))}
        </div>
      )}
      <div>
        <Button type="submit" disabled={!ready}>
          <Play className="size-4" aria-hidden /> {create.isPending ? 'Starting…' : 'Run walk-forward'}
        </Button>
      </div>
    </form>
  )
}
