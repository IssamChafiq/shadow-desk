import { useQueryClient } from '@tanstack/react-query'
import { Play, ShieldQuestion } from 'lucide-react'

import { getListStudiesQueryKey, useCreateRobustness, useListStudies } from '@/api/generated/endpoints/validation/validation'
import type { ProblemDetail, RunDetail, StudyOut } from '@/api/generated/model'
import { EmptyState } from '@/components/EmptyState'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { TERMINAL } from '@/features/jobs/jobStatus'
import { RobustnessReport } from '@/features/robustness/RobustnessReport'
import { StudyProgress } from '@/features/validation/StudyProgress'
import { formatDateTime } from '@/lib/format'

/** Poll period of an unfinished study: a fallback for a job that ended before anyone watched the job list. */
const UNFINISHED_POLL_MS = 5_000

function refusal(problem: ProblemDetail, status: number): string[] {
  if (status === 422 && problem.errors?.length) return problem.errors.map((e) => e.msg)
  return [problem.detail ?? problem.title ?? 'The request failed.']
}

/** How much of one run depends on luck, costs and the start date: its latest analysis, or the way to make one. */
export function RobustnessTab({ run }: { run: RunDetail }) {
  const queryClient = useQueryClient()
  const list = useListStudies(
    { kind: 'robustness', run_id: run.run_id, limit: 20 },
    {
      query: {
        refetchInterval: (q) => {
          const newest = q.state.data?.status === 200 ? q.state.data.data[0] : undefined
          return newest && !TERMINAL.has(newest.state) ? UNFINISHED_POLL_MS : false
        },
      },
    },
  )
  const create = useCreateRobustness({
    mutation: {
      // Returned, so that the button stays disabled until the new study is listed.
      onSuccess: (response) =>
        response.status === 202 ? queryClient.invalidateQueries({ queryKey: getListStudiesQueryKey() }) : undefined,
    },
  })
  const studies: StudyOut[] | undefined = list.data?.status === 200 ? list.data.data : undefined

  if (!studies) {
    if (!list.data && !list.isError) return <Skeleton className="h-40 w-full" aria-label="Loading the robustness analyses" />
    return (
      <p role="alert" className="text-sm text-destructive">
        The robustness analyses of this run could not be loaded. Is the API running?
      </p>
    )
  }

  const newest = studies[0]
  const finished = studies.find((s) => s.state === 'succeeded')
  const messages = create.isError
    ? ['The API could not be reached. Is it running?']
    : create.data && create.data.status !== 202
      ? refusal(create.data.data, create.data.status)
      : []
  const compute = (label: string) => (
    <div className="grid justify-items-center gap-2">
      <Button type="button" size="sm" disabled={create.isPending} onClick={() => create.mutate({ data: { run_id: run.run_id } })}>
        <Play className="size-4" aria-hidden /> {label}
      </Button>
      {messages.length > 0 && (
        <div role="alert" className="text-sm text-destructive">
          {messages.map((message) => (
            <p key={message}>{message}</p>
          ))}
        </div>
      )}
    </div>
  )

  if (!newest)
    return (
      <EmptyState icon={ShieldQuestion} title="No robustness analysis yet">
        <p className="mb-4">
          See how much of this result depends on luck, on the assumed costs and on the day it started. This adds no trials.
        </p>
        {compute('Compute robustness')}
      </EmptyState>
    )

  return (
    <div className="grid gap-4">
      {TERMINAL.has(newest.state) && <div className="justify-self-start">{compute('Compute again')}</div>}
      <StudyProgress study={newest} />
      {finished && finished !== newest && (
        <p className="text-sm text-muted-foreground">
          The results below are from an earlier analysis, made on {formatDateTime(finished.finished_at ?? finished.created_at)}.
        </p>
      )}
      {finished && <RobustnessReport key={finished.study_id} studyId={finished.study_id} run={run} />}
    </div>
  )
}
