import { useListJobs } from '@/api/generated/endpoints/jobs/jobs'
import type { JobRecord } from '@/api/generated/model'
import { isFinished } from '@/features/jobs/jobStatus'

/** Jobs listed in the drawer; older ones stay in the database but are not shown. */
export const RECENT_LIMIT = 30
/** Poll period while a job is queued or running, and while all is quiet. */
export const ACTIVE_POLL_MS = 2_000
export const IDLE_POLL_MS = 5_000

const anyActive = (jobs: JobRecord[] | undefined) => (jobs ?? []).some((job) => !isFinished(job))

/**
 * The most recent jobs, newest first, shared by the top-bar drawer and the completion toasts.
 * The list is filtered here rather than with `state=`, so one query serves both.
 */
export function useRecentJobs() {
  const query = useListJobs(
    { limit: RECENT_LIMIT },
    {
      query: {
        refetchInterval: (q) => {
          const jobs = q.state.data?.status === 200 ? q.state.data.data : undefined
          return anyActive(jobs) ? ACTIVE_POLL_MS : IDLE_POLL_MS
        },
        retry: false,
      },
    },
  )
  const jobs = query.data?.status === 200 ? query.data.data : undefined
  const active = (jobs ?? []).filter((job) => !isFinished(job))
  const recent = (jobs ?? []).filter(isFinished)
  return { ...query, jobs, active, recent }
}
