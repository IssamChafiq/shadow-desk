import { useQueryClient } from '@tanstack/react-query'
import { X } from 'lucide-react'
import { Link } from 'react-router'

import { getGetJobQueryKey, useCancelJob } from '@/api/generated/endpoints/jobs/jobs'
import { useGetHealth } from '@/api/generated/endpoints/system/system'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Progress } from '@/components/ui/progress'
import { ScrollArea } from '@/components/ui/scroll-area'
import { JobStateIcon } from '@/features/jobs/JobStateIcon'
import { STATE_LABEL, resultRunId } from '@/features/jobs/jobStatus'
import { useJobStream } from '@/features/jobs/useJobStream'
import { formatDateTime } from '@/lib/format'
import { cn } from '@/lib/utils'

interface JobCardProps {
  jobId: string
  /** Shown once the job has ended; omit to hide the dismiss button. */
  onDismiss?: () => void
  /** Height class of the log; the drawer uses a shorter one. */
  logClassName?: string
}

/** One job with live progress, its log and a cancel button (jobs never block the UI). */
export function JobCard({ jobId, onDismiss, logClassName = 'h-40' }: JobCardProps) {
  const queryClient = useQueryClient()
  const { job, finished, isError, data, mode } = useJobStream(jobId)
  const { data: healthData } = useGetHealth({ query: { refetchInterval: 30_000, retry: false } })
  const workerOffline = healthData?.status === 200 && healthData.data.worker_online === false
  const cancel = useCancelJob({
    mutation: { onSettled: () => queryClient.invalidateQueries({ queryKey: getGetJobQueryKey(jobId) }) },
  })

  if (isError || data?.status === 404) {
    return (
      <Card>
        <CardContent className="flex items-center justify-between gap-4 text-sm text-muted-foreground">
          This job is no longer known to the API.
          {onDismiss && (
            <Button variant="ghost" size="sm" onClick={onDismiss}>
              Dismiss
            </Button>
          )}
        </CardContent>
      </Card>
    )
  }
  if (!job) return null

  const runId = resultRunId(job)
  const events = [...(job.events ?? [])].reverse()
  return (
    <Card aria-label={`Job ${job.title}`}>
      <CardHeader className="flex flex-row items-center justify-between gap-4">
        <CardTitle className="flex min-w-0 items-center gap-2 text-sm">
          <JobStateIcon state={job.state} />
          <span className="truncate">{job.title}</span>
          <span className="shrink-0 font-normal text-muted-foreground">· {STATE_LABEL[job.state]}</span>
        </CardTitle>
        <div className="flex shrink-0 items-center gap-2">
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
          {finished && runId && (
            <Button variant="outline" size="sm" asChild>
              <Link to={`/runs/${runId}`}>Open run</Link>
            </Button>
          )}
          {finished && onDismiss && (
            <Button variant="ghost" size="icon" aria-label="Dismiss job" onClick={onDismiss}>
              <X className="size-4" />
            </Button>
          )}
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        {!finished && job.state === 'queued' && workerOffline && (
          <p role="status" className="text-xs text-amber-600 dark:text-amber-400">
            Worker offline: this job waits until `shadowdesk worker` runs (`just dev` starts it).
          </p>
        )}
        <div className="flex items-center gap-3">
          <Progress value={job.progress * 100} aria-label="Job progress" className="h-2" />
          <span className="num w-12 text-right text-xs text-muted-foreground">
            {Math.round(job.progress * 100)}%
          </span>
        </div>
        {job.state === 'failed' && job.error && <p className="text-xs text-destructive">{job.error}</p>}
        <ScrollArea className={cn('rounded-md border', logClassName)}>
          <ol className="divide-y text-xs">
            {events.map((event) => (
              <li key={event.id} className="flex gap-3 px-3 py-1.5">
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
        {!finished && mode === 'polling' && (
          <p className="text-xs text-muted-foreground">Live stream unavailable; updating every second.</p>
        )}
      </CardContent>
    </Card>
  )
}
