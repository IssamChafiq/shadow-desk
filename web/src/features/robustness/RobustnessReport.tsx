import { useGetRobustness } from '@/api/generated/endpoints/validation/validation'
import type { RunDetail } from '@/api/generated/model'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Skeleton } from '@/components/ui/skeleton'
import { useEngineLabel } from '@/features/engines/useEngineLabel'
import { BootstrapSection } from '@/features/robustness/BootstrapSection'
import { CostSection, StartSection } from '@/features/robustness/SensitivitySections'
import { formatDateTime } from '@/lib/format'

/** One finished analysis: luck, then costs, then the start date. */
export function RobustnessReport({ studyId, run }: { studyId: string; run: RunDetail }) {
  const query = useGetRobustness(studyId)
  const engineLabel = useEngineLabel()
  const data = query.data?.status === 200 ? query.data.data : undefined

  if (!data) {
    if (!query.data && !query.isError) return <Skeleton className="h-64 w-full" aria-label="Loading the analysis" />
    return (
      <p role="alert" className="text-sm text-destructive">
        This analysis could not be loaded.
      </p>
    )
  }
  const { study, result, trials } = data
  if (!result) return <p className="text-sm">This analysis has no stored result.</p>
  const trialNumber = run.assumptions.trial_count

  return (
    <div className="grid gap-6">
      <p className="text-sm text-muted-foreground">Computed {formatDateTime(study.finished_at ?? study.created_at)}.</p>
      {result.warnings.length > 0 && (
        <Alert>
          <AlertTitle>Warnings</AlertTitle>
          <AlertDescription>
            <ul className="list-disc pl-4">
              {result.warnings.map((warning, i) => (
                <li key={i}>{warning}</li>
              ))}
            </ul>
          </AlertDescription>
        </Alert>
      )}
      <BootstrapSection bootstrap={result.bootstrap} trials={trials} trialNumber={trialNumber} />
      <p className="text-sm text-muted-foreground">
        The cost and start-date variations below are not trials, because nothing is selected from them. Their figures always use the{' '}
        {engineLabel('reference')} engine, while the bootstrap uses the stored run's own returns.
      </p>
      <CostSection costs={result.costs} trials={trials} trialNumber={trialNumber} />
      <StartSection
        starts={result.starts}
        commonStart={result.common_start}
        lastSession={run.last_session}
        trials={trials}
        trialNumber={trialNumber}
      />
    </div>
  )
}
