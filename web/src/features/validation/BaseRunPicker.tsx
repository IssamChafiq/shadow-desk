import { History } from 'lucide-react'
import { useId } from 'react'
import { Link } from 'react-router'

import { useGetRun, useListRuns } from '@/api/generated/endpoints/runs/runs'
import { EmptyState } from '@/components/EmptyState'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { formatSession } from '@/lib/format'

/** How many recent runs the picker lists. */
const LIMIT = 50

interface Choice {
  runId: string
  strategy: string
  sleeves: string[]
  universe: string
  first: string
  last: string
}

function text({ runId, strategy, sleeves, universe, first, last }: Choice): string {
  const name = sleeves.length ? `stack of ${sleeves.join(' + ')}` : strategy
  return `${name} · ${universe} · ${formatSession(first)} to ${formatSession(last)} · ${runId.split('-').at(-1)}`
}

/** The stored run a study starts from: its config is the base of every configuration tried. */
export function BaseRunPicker({ runId, onSelect }: { runId: string | null; onSelect: (runId: string) => void }) {
  const id = useId()
  const list = useListRuns({ limit: LIMIT })
  const page = list.data?.status === 200 ? list.data.data : undefined
  const older = runId !== null && page !== undefined && !page.items.some((r) => r.run_id === runId)
  const detail = useGetRun(runId ?? '', { query: { enabled: older } })
  const run = older && detail.data?.status === 200 ? detail.data.data : undefined

  if (list.isError || (list.data && !page))
    return (
      <p role="alert" className="text-sm text-destructive">
        Runs could not be loaded. Is the API running?
      </p>
    )
  if (!page) return <Skeleton className="h-8 w-full max-w-xl" aria-label="Loading runs" />
  if (page.items.length === 0)
    return (
      <EmptyState icon={History} title="No runs yet">
        A study starts from a stored run.{' '}
        <Link to="/lab" className="underline underline-offset-2">
          Build one in the Lab
        </Link>
        .
      </EmptyState>
    )

  const choices: Choice[] = page.items.map((r) => ({
    runId: r.run_id,
    strategy: r.strategy,
    sleeves: r.sleeves ?? [],
    universe: r.universe ?? `${r.symbols} symbol(s)`,
    first: r.first_session,
    last: r.last_session,
  }))
  if (run)
    choices.push({
      runId: run.run_id,
      strategy: run.config.strategy,
      sleeves: run.config.sleeves?.map((s) => s.strategy) ?? [],
      universe: run.universe ? `${run.universe.name} v${run.universe.version}` : `${run.symbols.length} symbol(s)`,
      first: run.first_session,
      last: run.last_session,
    })
  const notFound = older && detail.data?.status === 404
  const failed = older && !notFound && (detail.isError || (detail.data !== undefined && !run))

  return (
    <div className="grid gap-1.5">
      <Label htmlFor={id}>Base run</Label>
      <Select value={choices.some((c) => c.runId === runId) ? runId! : ''} onValueChange={onSelect}>
        <SelectTrigger id={id} className="w-full max-w-xl">
          <SelectValue placeholder={older && !notFound && !failed ? 'Loading the run…' : 'Pick a run'} />
        </SelectTrigger>
        <SelectContent>
          {choices.map((c) => (
            <SelectItem key={c.runId} value={c.runId}>
              {text(c)}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {notFound && (
        <p role="alert" className="text-sm text-destructive">
          Run {runId} was not found. Pick another run.
        </p>
      )}
      {failed && (
        <p role="alert" className="text-sm text-destructive">
          Run {runId} could not be loaded.
        </p>
      )}
    </div>
  )
}
