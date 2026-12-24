import type { SweepOut, SweepPoint } from '@/api/generated/model'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { formatSweepMetric } from '@/features/sweeps/metrics'
import { SweepHeatmap } from '@/features/sweeps/SweepHeatmap'
import { SweepTable } from '@/features/sweeps/SweepTable'
import { useBaseRun } from '@/features/sweeps/useBaseRun'
import { axisLabel, formatAxisValue, type Scalar } from '@/features/validation/axes'
import { TrialNote } from '@/features/validation/TrialNote'
import { formatInteger } from '@/lib/format'

/** A finished sweep: the best point with its luck correction, then whether it is stable. */
export function SweepResults({ sweep }: { sweep: SweepOut & { result: NonNullable<SweepOut['result']> } }) {
  const { result, trials, study } = sweep
  const { options } = useBaseRun(study.base_run_id)
  const labelOf = (path: string) => axisLabel(path, options)
  const describe = (point: SweepPoint) =>
    result.axes.map((a) => `${labelOf(a.path)} ${formatAxisValue((point.values[a.path] as Scalar | undefined) ?? null)}`).join(', ')
  const ran = result.points.filter((p) => !p.error)
  const refused = result.points.filter((p) => p.error)
  // The first of the highest, as the server picks it for ``trials``.
  const best = ran.reduce<SweepPoint | null>((top, p) => (p.sharpe !== null && (top === null || p.sharpe > top.sharpe!) ? p : top), null)

  return (
    <div className="grid gap-5">
      {best ? (
        <div className="grid gap-1">
          <p className="flex flex-wrap items-baseline gap-2">
            <span className="text-lg font-semibold">Best Sharpe {formatSweepMetric('sharpe', best.sharpe)}</span>
            <TrialNote trials={trials} />
          </p>
          <p className="num text-sm">{describe(best)}</p>
          <p className="text-sm text-muted-foreground">
            The best of {formatInteger(ran.length)} tries looks good partly by luck. The DSR corrects for that.
          </p>
        </div>
      ) : (
        <p className="text-sm">No point of this sweep has a Sharpe ratio, so there is no best one.</p>
      )}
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
      <SweepHeatmap result={result} labelOf={labelOf} />
      <section aria-label="All points" className="grid gap-2">
        <h3 className="text-sm font-medium">All points</h3>
        <SweepTable points={result.points} paths={result.axes.map((a) => a.path)} labelOf={labelOf} />
      </section>
      {refused.length > 0 && (
        <section aria-label="Refused points" className="grid gap-1">
          <h3 className="text-sm font-medium">Refused points ({formatInteger(refused.length)}), not counted as trials</h3>
          <ul className="num list-disc pl-5 text-sm">
            {refused.map((point) => (
              <li key={point.index}>
                {describe(point)}: {point.error}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}
