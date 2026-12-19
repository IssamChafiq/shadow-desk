import { ListTodo } from 'lucide-react'
import { Link } from 'react-router'

import { useGetHealth } from '@/api/generated/endpoints/system/system'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { ScrollArea } from '@/components/ui/scroll-area'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle, SheetTrigger } from '@/components/ui/sheet'
import { JobCard } from '@/features/jobs/JobCard'
import { JobStateIcon } from '@/features/jobs/JobStateIcon'
import { STATE_LABEL, resultRunId } from '@/features/jobs/jobStatus'
import { useRecentJobs } from '@/features/jobs/useRecentJobs'
import { formatDateTime } from '@/lib/format'

/** Top-bar button with the active-job count, opening every recent job with live progress. */
export function JobsDrawer() {
  const { active, recent, jobs } = useRecentJobs()
  const { data: healthData } = useGetHealth({ query: { refetchInterval: 30_000, retry: false } })
  const workerOffline = healthData?.status === 200 && healthData.data.worker_online === false
  const label = active.length > 0 ? `Jobs, ${active.length} active` : 'Jobs'

  return (
    <Sheet>
      <SheetTrigger asChild>
        <Button variant="ghost" size="sm" aria-label={label} className="gap-2">
          <ListTodo />
          <span className="text-xs">Jobs</span>
          {active.length > 0 && (
            <span aria-hidden className="num rounded-full bg-primary px-1.5 text-[10px] leading-4 text-primary-foreground">
              {active.length}
            </span>
          )}
        </Button>
      </SheetTrigger>
      <SheetContent className="w-full gap-0 sm:max-w-lg">
        <SheetHeader>
          <SheetTitle>Jobs</SheetTitle>
          <SheetDescription>Backtests and data refreshes run in the worker. You can leave this page.</SheetDescription>
        </SheetHeader>
        <ScrollArea className="min-h-0 flex-1">
          <div className="space-y-4 px-4 pb-4">
            {workerOffline && (
              <Alert>
                <AlertTitle>Worker offline</AlertTitle>
                <AlertDescription>
                  Queued jobs wait until the worker runs. `just dev` starts it with the API.
                </AlertDescription>
              </Alert>
            )}
            {jobs === undefined && <p className="text-sm text-muted-foreground">Jobs are unavailable while the API is offline.</p>}
            {jobs !== undefined && jobs.length === 0 && <p className="text-sm text-muted-foreground">No jobs yet.</p>}
            {active.length > 0 && (
              <section aria-label="Active jobs" className="space-y-3">
                {active.map((job) => (
                  <JobCard key={job.id} jobId={job.id} logClassName="h-28" />
                ))}
              </section>
            )}
            {recent.length > 0 && (
              <section aria-label="Recent jobs">
                <h3 className="mb-2 text-xs font-medium text-muted-foreground">Recent</h3>
                <ol className="divide-y rounded-md border text-sm">
                  {recent.map((job) => {
                    const runId = resultRunId(job)
                    return (
                      <li key={job.id} className="flex items-center gap-2 px-3 py-2">
                        <JobStateIcon state={job.state} />
                        <span className="min-w-0 flex-1 truncate" title={job.error ?? job.title}>
                          {job.title}
                        </span>
                        <span className="shrink-0 text-xs text-muted-foreground">{STATE_LABEL[job.state]}</span>
                        <time className="num shrink-0 text-xs text-muted-foreground">{formatDateTime(job.finished_at)}</time>
                        {runId && (
                          <Link className="shrink-0 text-xs underline-offset-2 hover:underline" to={`/runs/${runId}`}>
                            Open
                          </Link>
                        )}
                      </li>
                    )
                  })}
                </ol>
              </section>
            )}
          </div>
        </ScrollArea>
      </SheetContent>
    </Sheet>
  )
}
