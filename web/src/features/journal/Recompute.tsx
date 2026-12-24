import { useQueryClient } from '@tanstack/react-query'
import { RefreshCw } from 'lucide-react'
import { useState } from 'react'

import { getListJobsQueryKey } from '@/api/generated/endpoints/jobs/jobs'
import { useRecomputeSession } from '@/api/generated/endpoints/sessions/sessions'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { useActiveJob } from '@/features/data/useActiveJob'
import { JobCard } from '@/features/jobs/JobCard'
import { useRecentJobs } from '@/features/jobs/useRecentJobs'
import { mapProblem } from '@/lib/schemaForm/problems'

/**
 * Replay one journaled day as a new revision. The job is watched here; `JobNotifier`
 * refreshes the session queries when it ends. Mount with a key per account and date.
 */
export function Recompute({ accountId, date }: { accountId: string; date: string }) {
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const [errors, setErrors] = useState<string[]>([])
  const [jobId, setJobId] = useActiveJob(`shadowdesk.journal.recompute.${accountId}.${date}`)
  const { active } = useRecentJobs()
  const recompute = useRecomputeSession({
    mutation: {
      onSuccess: (response) => {
        if (response.status !== 202) {
          setErrors(mapProblem(response.data, () => false).form)
          return
        }
        setOpen(false)
        setJobId(response.data.job_id)
        void queryClient.invalidateQueries({ queryKey: getListJobsQueryKey() })
      },
      onError: () => setErrors(['The recompute could not be started. Is the API running?']),
    },
  })
  const busy = recompute.isPending || active.some((job) => job.kind === 'paper_session')

  const change = (next: boolean) => {
    setErrors([])
    setOpen(next)
  }

  return (
    <div className="space-y-3">
      <Button variant="outline" size="sm" disabled={busy} onClick={() => change(true)}>
        <RefreshCw className="size-4" aria-hidden /> Recompute
      </Button>
      {jobId && <JobCard jobId={jobId} onDismiss={() => setJobId(null)} />}
      <Dialog open={open} onOpenChange={change}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Recompute session {date}</DialogTitle>
            <DialogDescription>
              The day is replayed with the data stored now and saved as a new revision. The old revision is kept and stays readable. Later
              sessions are not rewritten: they are marked as stale if the closing state changes.
            </DialogDescription>
          </DialogHeader>
          {errors.length > 0 && (
            <div role="alert" className="text-sm text-destructive">
              {errors.map((message) => (
                <p key={message}>{message}</p>
              ))}
            </div>
          )}
          <DialogFooter>
            <Button variant="outline" onClick={() => change(false)}>
              Cancel
            </Button>
            <Button
              disabled={busy}
              onClick={() => {
                setErrors([])
                recompute.mutate({ data: { account_id: accountId, date } })
              }}
            >
              Create new revision
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
