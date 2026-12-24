import { Play } from 'lucide-react'
import { type FormEvent, useState } from 'react'

import { useCreateSweep } from '@/api/generated/endpoints/sweeps/sweeps'
import type { ParamAxis, RunDetail, SweepRequest, SweepRequestMethod } from '@/api/generated/model'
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

interface SweepFormProps {
  runId: string
  onSubmitted: (studyId: string) => void
}

/** Which parameters to vary from a stored run, and how many configurations to try. */
export function SweepForm({ runId, onSubmitted }: SweepFormProps) {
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

function Fields({ run, options, onSubmitted }: { run: RunDetail; options: AxisOption[]; onSubmitted: (studyId: string) => void }) {
  const create = useCreateSweep()
  const [form, setForm] = useState(() => ({
    drafts: [emptyDraft()],
    method: 'grid' as SweepRequestMethod,
    maxPoints: '100',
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

  const random = form.method === 'random'
  const parsed = form.drafts.map((draft) => {
    const option = options.find((o) => o.path === draft.path)
    const result = option ? draftValues(draft, option) : null
    return result && !result.error ? { path: draft.path, values: result.values } : null
  })
  const axes = parsed.filter((a): a is ParamAxis => a !== null)
  const complete = axes.length > 0 && axes.length === form.drafts.length
  const maxPoints = Number(form.maxPoints)
  const maxValid = Number.isInteger(maxPoints) && maxPoints >= 2 && maxPoints <= 200
  const seed = Number(form.seed)
  const seedValid = form.seed.trim() !== '' && Number.isSafeInteger(seed)
  const points = complete && maxValid ? pointCount(axes, form.method, maxPoints) : 0

  let blocked: string | null = null
  if (!maxValid) blocked = 'Max points must be a whole number from 2 to 200.'
  else if (random && !seedValid) blocked = 'The seed must be a whole number.'
  else if (points === 1) blocked = 'A sweep needs at least 2 points: add values.'
  else if (points > maxPoints)
    blocked = `The grid has ${formatInteger(points)} points, more than the maximum of ${formatInteger(maxPoints)}. Use fewer values or a random draw.`
  const ready = complete && blocked === null && !create.isPending

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!ready) return
    setErrors(NO_ERRORS)
    const data: SweepRequest = {
      run_id: run.run_id,
      axes,
      method: form.method,
      max_points: maxPoints,
      ...(random && { seed }),
      ...(form.start && form.start !== run.config.start && { start: form.start }),
      ...(form.end && form.end !== run.config.end && { end: form.end }),
    }
    try {
      const response = await create.mutateAsync({ data })
      if (response.status === 202) onSubmitted(response.data.study_id)
      else if (response.status === 422) setErrors(splitAxisErrors(response.data))
      else setErrors({ ...NO_ERRORS, form: [response.data.detail ?? response.data.title ?? 'The request failed.'] })
    } catch {
      setErrors({ ...NO_ERRORS, form: ['The API could not be reached. Is it running?'] })
    }
  }

  const date = (name: 'start' | 'end', label: string) => (
    <div className="grid gap-1.5">
      <Label htmlFor={`sweep-${name}`}>{label}</Label>
      <Input
        id={`sweep-${name}`}
        type="date"
        value={form[name]}
        aria-invalid={errors.fields[name] ? true : undefined}
        aria-describedby={errors.fields[name] ? `sweep-${name}-error` : undefined}
        onChange={(e) => update({ [name]: e.target.value })}
      />
      {errors.fields[name] && (
        <p id={`sweep-${name}-error`} role="alert" className="max-w-xs text-xs text-destructive">
          {errors.fields[name]}
        </p>
      )}
    </div>
  )
  const number = (name: 'maxPoints' | 'seed', label: string) => (
    <div className="grid gap-1.5">
      <Label htmlFor={`sweep-${name}`}>{label}</Label>
      <Input id={`sweep-${name}`} className="num w-28" inputMode="numeric" value={form[name]} onChange={(e) => update({ [name]: e.target.value })} />
    </div>
  )

  return (
    <form aria-label="New sweep" noValidate onSubmit={(e) => void submit(e)} className="grid gap-4">
      <AxesForm options={options} drafts={form.drafts} onChange={(drafts) => update({ drafts })} maxAxes={4} errors={errors.axes} />
      <div className="flex flex-wrap items-start gap-3">
        <div className="grid gap-1.5">
          <Label htmlFor="sweep-method">Method</Label>
          <Select value={form.method} onValueChange={(method) => update({ method: method as SweepRequestMethod })}>
            <SelectTrigger id="sweep-method" className="w-48">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="grid">Every combination</SelectItem>
              <SelectItem value="random">Random draw</SelectItem>
            </SelectContent>
          </Select>
        </div>
        {number('maxPoints', 'Max points')}
        {random && number('seed', 'Seed')}
        {date('start', 'Start')}
        {date('end', 'End')}
      </div>
      <div className="grid gap-1">
        {points > 0 && (
          <p className="num text-sm">
            {formatInteger(points)} {points === 1 ? 'point' : 'points'}
            {random && ` drawn from ${formatInteger(gridSize(axes))} combinations`}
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
          <Play className="size-4" aria-hidden /> {create.isPending ? 'Starting…' : 'Run sweep'}
        </Button>
      </div>
    </form>
  )
}
