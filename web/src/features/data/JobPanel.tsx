import { useQueryClient } from '@tanstack/react-query'
import { Ban, CircleCheck, CircleAlert, LoaderCircle, X } from 'lucide-react'
import { useEffect, useRef } from 'react'

import { getListDataSymbolsQueryKey, getGetDataQualityQueryKey } from '@/api/generated/endpoints/data/data'
import { useCancelJob, useGetJob } from '@/api/generated/endpoints/jobs/jobs'
import { getGetHealthQueryKey } from '@/api/generated/endpoints/system/system'
import type { JobRecord, JobState } from '@/api/generated/model'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Progress } from '@/components/ui/progress'
import { ScrollArea } from '@/components/ui/scroll-area'
import { formatDateTime } from '@/lib/format'
import { cn } from '@/lib/utils'

const TERMINAL: ReadonlySet<JobState> = new Set(['succeeded', 'failed', 'cancelled'])

function StateIcon({ state }: { state: JobState }) {
  if (state === 'succeeded') return <CircleCheck aria-hidden className="size-4 text-pnl-up" />
  if (state === 'failed') return <CircleAlert aria-hidden className="size-4 text-destructive" />
  if (state === 'cancelled') return <Ban aria-hidden className="size-4 text-muted-foreground" />
  return <LoaderCircle aria-hidden className="size-4 animate-spin text-muted-foreground" />
}

const STATE_LABEL: Record<JobState, string> = {
  queued: 'Queued',
  running: 'Running',
  succeeded: 'Finished',
  failed: 'Failed',
  cancelled: 'Cancelled',
}

interface JobPanelProps {
  jobId: string
  onDismiss: () => void
}

export function JobPanel({ jobId, onDismiss }: JobPanelProps) {
  const queryClient = useQueryClient()
  const { data, isError } = useGetJob(jobId, {
    query: {
      refetchInterval: (query) => {
        const job = query.state.data?.status === 200 ? query.state.data.data : undefined
        return job && TERMINAL.has(job.state) ? false : 750
      },
    },
  })
  const cancel = useCancelJob()
  const job: JobRecord | undefined = data?.status === 200 ? data.data : undefined
  const finished = job ? TERMINAL.has(job.state) : false

  // When the job ends, refresh everything it may have changed (coverage, quality, freshness).
  const invalidated = useRef(false)
  useEffect(() => {
    if (finished && !invalidated.current) {
      invalidated.current = true
      void queryClient.invalidateQueries({ queryKey: getListDataSymbolsQueryKey() })
      void queryClient.invalidateQueries({ queryKey: getGetDataQualityQueryKey() })
      void queryClient.invalidateQueries({ queryKey: getGetHealthQueryKey() })
    }
  }, [finished, queryClient])

  if (isError || data?.status === 404) {
    return (
      <Card>
        <CardContent className="flex items-center justify-between gap-4 text-sm text-muted-foreground">
          The last data job is no longer known to the API (it was restarted).
          <Button variant="ghost" size="sm" onClick={onDismiss}>
            Dismiss
          </Button>
        </CardContent>
      </Card>
    )
  }
  if (!job) return null

  const events = [...(job.events ?? [])].reverse()
  return (
    <Card aria-label="Data job">
      <CardHeader className="flex flex-row items-center justify-between gap-4">
        <CardTitle className="flex items-center gap-2 text-sm">
          <StateIcon state={job.state} />
          <span>{job.title}</span>
          <span className="font-normal text-muted-foreground">· {STATE_LABEL[job.state]}</span>
        </CardTitle>
        <div className="flex items-center gap-2">
          {!finished && (
            <Button
              variant="outline"
              size="sm"
              disabled={job.cancel_requested || cancel.isPending}
              onClick={() => cancel.mutate({ jobId })}
            >
              {job.cancel_requested ? 'Cancelling…' : 'Cancel'}
            </Button>
          )}
          {finished && (
            <Button variant="ghost" size="icon" aria-label="Dismiss job" onClick={onDismiss}>
              <X className="size-4" />
            </Button>
          )}
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex items-center gap-3">
          <Progress value={job.progress * 100} aria-label="Job progress" className="h-2" />
          <span className="num w-12 text-right text-xs text-muted-foreground">
            {Math.round(job.progress * 100)}%
          </span>
        </div>
        <ScrollArea className="h-40 rounded-md border">
          <ol className="divide-y text-xs">
            {events.map((event, i) => (
              <li key={`${event.at}-${i}`} className="flex gap-3 px-3 py-1.5">
                <time className="num shrink-0 text-muted-foreground">{formatDateTime(event.at)}</time>
                <span
                  className={cn(
                    event.level === 'error' && 'text-destructive',
                    event.level === 'warn' && 'text-amber-600 dark:text-amber-400',
                  )}
                >
                  {event.message}
                </span>
              </li>
            ))}
          </ol>
        </ScrollArea>
      </CardContent>
    </Card>
  )
}
