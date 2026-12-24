import type { StudyOut } from '@/api/generated/model'
import { JobCard } from '@/features/jobs/JobCard'
import { JobStateIcon } from '@/features/jobs/JobStateIcon'
import { STATE_LABEL } from '@/features/jobs/jobStatus'

/**
 * A study that has no result: live progress with cancel while it is queued or running,
 * and why it ended if it failed or was cancelled. Nothing once it has succeeded.
 */
export function StudyProgress({ study }: { study: StudyOut }) {
  const { state, job_id: jobId, error } = study
  if (state === 'succeeded') return null
  if (state === 'failed' || state === 'cancelled')
    return (
      <p role="status" className="flex items-start gap-2 rounded-md border p-3 text-sm">
        <JobStateIcon state={state} />
        <span>
          {state === 'failed'
            ? `This study failed: ${error ?? 'no reason was recorded.'}`
            : `This study was cancelled before it finished, so there is no result.${error ? ` ${error}` : ''}`}
        </span>
      </p>
    )
  if (jobId !== null) return <JobCard jobId={jobId} logClassName="h-24" />
  return (
    <p role="status" className="flex items-center gap-2 rounded-md border p-3 text-sm">
      <JobStateIcon state={state} />
      {STATE_LABEL[state]}: no live progress is available for this study.
    </p>
  )
}
