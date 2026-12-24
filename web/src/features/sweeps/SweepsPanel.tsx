import { useQueryClient } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { Link, useSearchParams } from 'react-router'

import { useGetSweep } from '@/api/generated/endpoints/sweeps/sweeps'
import { getListStudiesQueryKey } from '@/api/generated/endpoints/validation/validation'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { TERMINAL } from '@/features/jobs/jobStatus'
import { SweepForm } from '@/features/sweeps/SweepForm'
import { SweepResults } from '@/features/sweeps/SweepResults'
import { BaseRunPicker } from '@/features/validation/BaseRunPicker'
import { StudyList } from '@/features/validation/StudyList'
import { StudyProgress } from '@/features/validation/StudyProgress'

/** Poll period of an unfinished sweep: a fallback for a job that ended before anyone watched the job list. */
const UNFINISHED_POLL_MS = 5_000

/** Parameter sweeps. The base run (``?run=``) and the open sweep (``?study=``) live in the URL. */
export function SweepsPanel() {
  const queryClient = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const runId = searchParams.get('run')
  const studyId = searchParams.get('study')

  const setParams = (changes: Record<string, string | null>, replace = false) =>
    setSearchParams(
      (params) => {
        for (const [key, value] of Object.entries(changes)) {
          if (value === null) params.delete(key)
          else params.set(key, value)
        }
        return params
      },
      { replace },
    )
  const open = (study: string) => setParams({ study })

  if (studyId) return <OpenSweep key={studyId} studyId={studyId} onNew={(run) => setParams(run ? { study: null, run } : { study: null })} />

  return (
    <div className="grid gap-6">
      <BaseRunPicker runId={runId} onSelect={(run) => setParams({ run }, true)} />
      {runId && (
        <SweepForm
          runId={runId}
          onSubmitted={(study) => {
            void queryClient.invalidateQueries({ queryKey: getListStudiesQueryKey() })
            open(study)
          }}
        />
      )}
      <section className="grid gap-2">
        <h2 className="text-sm font-medium">Earlier sweeps</h2>
        <StudyList kind="sweep" selectedId={null} onSelect={open} />
      </section>
    </div>
  )
}

function OpenSweep({ studyId, onNew }: { studyId: string; onNew: (baseRunId: string | null) => void }) {
  const query = useGetSweep(studyId, {
    query: {
      refetchInterval: (q) => {
        const study = q.state.data?.status === 200 ? q.state.data.data.study : undefined
        return study && !TERMINAL.has(study.state) ? UNFINISHED_POLL_MS : false
      },
    },
  })
  const sweep = query.data?.status === 200 ? query.data.data : undefined
  const newSweep = (
    <Button type="button" variant="outline" size="sm" onClick={() => onNew(sweep?.study.base_run_id ?? null)}>
      <Plus className="size-4" aria-hidden /> New sweep
    </Button>
  )

  if (!sweep) {
    if (!query.data && !query.isError) return <Skeleton className="h-32 w-full" aria-label="Loading the sweep" />
    return (
      <div className="grid justify-items-start gap-3">
        <p role="alert" className="text-sm text-destructive">
          {query.data?.status === 404 ? `There is no sweep ${studyId}.` : 'This sweep could not be loaded. Is the API running?'}
        </p>
        {newSweep}
      </div>
    )
  }

  const { study, result } = sweep
  return (
    <div className="grid gap-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="font-medium">{study.label}</h2>
          <p className="text-xs text-muted-foreground">
            Base run{' '}
            <Link to={`/runs/${study.base_run_id}`} className="font-mono underline underline-offset-2">
              {study.base_run_id}
            </Link>
          </p>
        </div>
        {newSweep}
      </div>
      <StudyProgress study={study} />
      {study.state === 'succeeded' &&
        (result ? <SweepResults sweep={{ ...sweep, result }} /> : <p className="text-sm">This sweep has no stored result.</p>)}
    </div>
  )
}
