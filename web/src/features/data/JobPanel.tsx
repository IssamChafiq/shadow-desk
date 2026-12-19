import { JobCard } from '@/features/jobs/JobCard'

interface JobPanelProps {
  jobId: string
  onDismiss: () => void
}

/** The Data page's refresh job, streamed live; the drawer and toasts show it too. */
export function JobPanel({ jobId, onDismiss }: JobPanelProps) {
  return <JobCard jobId={jobId} onDismiss={onDismiss} />
}
