import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'

import type { JobRecord } from '@/api/generated/model'
import { invalidateAfterJob, resultRunId } from '@/features/jobs/jobStatus'
import { useRecentJobs } from '@/features/jobs/useRecentJobs'

/**
 * Shows a toast when a job ends, wherever the user is, and refreshes the
 * queries it changed. Jobs already finished when the app loads are not announced.
 */
export function JobNotifier() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const { jobs } = useRecentJobs()
  const known = useRef<Set<string> | null>(null)

  useEffect(() => {
    if (!jobs) return
    const finished = jobs.filter((job) => job.finished_at)
    if (known.current === null) {
      known.current = new Set(finished.map((job) => job.id))
      return
    }
    for (const job of finished) {
      if (known.current.has(job.id)) continue
      known.current.add(job.id)
      invalidateAfterJob(queryClient, job)
      announce(job, (path) => void navigate(path))
    }
  }, [jobs, queryClient, navigate])

  return null
}

function announce(job: JobRecord, navigate: (path: string) => void) {
  const runId = resultRunId(job)
  const action = runId ? { label: 'Open run', onClick: () => navigate(`/runs/${runId}`) } : undefined
  if (job.state === 'succeeded') toast.success(`${job.title} finished`, { id: job.id, action })
  else if (job.state === 'failed')
    toast.error(`${job.title} failed`, { id: job.id, description: job.error ?? undefined, duration: 10_000 })
  else toast(`${job.title} cancelled`, { id: job.id })
}
