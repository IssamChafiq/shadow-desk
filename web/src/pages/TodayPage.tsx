import { useQueryClient } from '@tanstack/react-query'
import { LayoutDashboard, Play, TriangleAlert } from 'lucide-react'
import { Link } from 'react-router'
import { toast } from 'sonner'

import { getListJobsQueryKey } from '@/api/generated/endpoints/jobs/jobs'
import { useListPaperAccounts } from '@/api/generated/endpoints/paper/paper'
import { useGetToday, useRunToday } from '@/api/generated/endpoints/sessions/sessions'
import { EmptyState } from '@/components/EmptyState'
import { PageHeader } from '@/components/PageHeader'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { useActiveJob } from '@/features/data/useActiveJob'
import { JobCard } from '@/features/jobs/JobCard'
import { useRecentJobs } from '@/features/jobs/useRecentJobs'
import { Activity } from '@/features/today/Activity'
import { LeaderboardCards } from '@/features/today/LeaderboardCards'
import { StatusBanner } from '@/features/today/StatusBanner'
import { mapProblem } from '@/lib/schemaForm/problems'

export function TodayPage() {
  const queryClient = useQueryClient()
  const today = useGetToday()
  const list = useListPaperAccounts()
  const [jobId, setJobId] = useActiveJob('shadowdesk.today.activeJob')
  const { active } = useRecentJobs()
  const run = useRunToday({
    mutation: {
      onSuccess: (response) => {
        if (response.status !== 202) {
          toast.error(mapProblem(response.data, () => false).form.join(' '))
          return
        }
        setJobId(response.data.job_id)
        void queryClient.invalidateQueries({ queryKey: getListJobsQueryKey() })
      },
      onError: () => toast.error('The session could not be started. Is the API running?'),
    },
  })

  const accounts = today.data?.status === 200 ? today.data.data.accounts : undefined
  const details = list.data?.status === 200 ? list.data.data : undefined
  const failed = today.isError || (today.data !== undefined && today.data.status !== 200)
  const busy = run.isPending || active.some((job) => job.kind === 'paper_session')
  const behind = accounts?.some((a) => a.state !== 'done' && a.state !== 'not_started')

  return (
    <>
      <PageHeader
        title="Today"
        description="What every paper account did in the latest session."
        actions={
          behind && (
            <Button size="lg" disabled={busy} onClick={() => run.mutate({})}>
              <Play className="size-4" aria-hidden /> Run today
            </Button>
          )
        }
      />
      <div className="space-y-6">
        {jobId && <JobCard jobId={jobId} onDismiss={() => setJobId(null)} />}
        {failed ? (
          <EmptyState icon={TriangleAlert} title="Today could not be loaded">
            Is the API running? Start it with <code>just dev</code>, then reload this page.
          </EmptyState>
        ) : !accounts ? (
          <Skeleton className="h-40 w-full" />
        ) : accounts.length === 0 ? (
          <EmptyState icon={LayoutDashboard} title="No paper accounts yet">
            Create one on the{' '}
            <Link to="/paper-accounts" className="underline underline-offset-2">
              Paper accounts
            </Link>{' '}
            page, then run today&apos;s session here.
          </EmptyState>
        ) : (
          <>
            <StatusBanner accounts={accounts} busy={busy} onRetry={(id) => run.mutate({ data: { accounts: [id] } })} />
            {/* Results never show without their assumptions, which only the accounts list carries. */}
            {details ? (
              <>
                <LeaderboardCards accounts={accounts} details={details} />
                <Activity accounts={accounts} />
              </>
            ) : list.isError || list.data ? (
              <p role="alert" className="text-sm text-destructive">
                The leaderboard could not be loaded. Reload this page to try again.
              </p>
            ) : (
              <Skeleton className="h-40 w-full" />
            )}
          </>
        )}
      </div>
    </>
  )
}
