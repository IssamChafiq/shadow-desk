import { useListStudies } from '@/api/generated/endpoints/validation/validation'
import type { StudyKind } from '@/api/generated/model'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { JobStateIcon } from '@/features/jobs/JobStateIcon'
import { STATE_LABEL } from '@/features/jobs/jobStatus'
import { formatDateTime } from '@/lib/format'

interface StudyListProps {
  kind: StudyKind
  selectedId: string | null
  onSelect: (studyId: string) => void
}

/** Earlier studies of one kind, newest first (the API's order), to reopen one. */
export function StudyList({ kind, selectedId, onSelect }: StudyListProps) {
  const query = useListStudies({ kind, limit: 50 })
  const studies = query.data?.status === 200 ? query.data.data : undefined
  if (query.isError || (query.data && !studies))
    return (
      <p role="alert" className="text-sm text-destructive">
        Earlier studies could not be loaded.
      </p>
    )
  if (!studies) return <Skeleton className="h-16 w-full" aria-label="Loading studies" />
  if (studies.length === 0) return <p className="text-sm text-muted-foreground">No earlier studies.</p>
  return (
    <ul aria-label="Earlier studies" className="max-h-80 space-y-1 overflow-y-auto">
      {studies.map((study) => (
        <li key={study.study_id}>
          <Button
            type="button"
            variant={study.study_id === selectedId ? 'secondary' : 'ghost'}
            aria-current={study.study_id === selectedId ? 'true' : undefined}
            className="h-auto w-full flex-col items-start gap-0.5 py-2 text-left whitespace-normal"
            onClick={() => onSelect(study.study_id)}
          >
            <span>{study.label}</span>
            <span className="flex items-center gap-1.5 text-xs font-normal text-muted-foreground">
              <JobStateIcon state={study.state} />
              {STATE_LABEL[study.state]} · {formatDateTime(study.created_at)}
              {study.post_vault && <Badge variant="outline">post-vault</Badge>}
            </span>
          </Button>
        </li>
      ))}
    </ul>
  )
}
