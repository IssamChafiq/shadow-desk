import type { BootstrapResult, TrialContext } from '@/api/generated/model'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { IntervalChart } from '@/features/robustness/IntervalChart'
import { zeroSentence } from '@/features/robustness/words'
import { formatMetric, metricLabel } from '@/features/runs/metricFormat'
import { TrialNote } from '@/features/validation/TrialNote'
import { formatInteger, formatNumber, formatPercent } from '@/lib/format'

const METRICS = ['cagr', 'sharpe', 'max_drawdown'] as const

interface BootstrapSectionProps {
  bootstrap: BootstrapResult | null
  trials: TrialContext
  trialNumber: number
}

/**
 * Luck: the run's daily returns resampled in blocks give a range for each metric,
 * that is how far it could have moved had the same kind of days come in another order.
 */
export function BootstrapSection({ bootstrap, trials, trialNumber }: BootstrapSectionProps) {
  const level = bootstrap ? formatPercent(bootstrap.confidence, 0) : ''
  return (
    <section aria-label="Bootstrap" className="grid gap-2">
      <h3 className="text-sm font-medium">Luck: bootstrap intervals</h3>
      {!bootstrap ? (
        <p className="text-sm">No bootstrap intervals for this run. The warnings say why.</p>
      ) : (
        <>
          <p className="num text-sm text-muted-foreground">
            The run's daily returns were reshuffled into {formatInteger(bootstrap.paths)} alternative histories, in blocks of{' '}
            {formatNumber(bootstrap.block_length, 1)} sessions on average. Each {level} interval holds the middle {level} of the results.
          </p>
          <div className="overflow-auto rounded-md border">
            <Table aria-label="Bootstrap intervals">
              <TableHeader>
                <TableRow>
                  <TableHead>Metric</TableHead>
                  <TableHead className="text-right">Estimate</TableHead>
                  <TableHead>{level} interval</TableHead>
                  <TableHead>Chart</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {METRICS.map((key) => {
                  const { estimate, low, high } = bootstrap[key]
                  const [value, from, to] = [estimate, low, high].map((v) => formatMetric(key, v)) as [string, string, string]
                  return (
                    <TableRow key={key}>
                      <TableCell>
                        <span className="flex flex-wrap items-center gap-2">
                          {metricLabel(key)}
                          {key === 'sharpe' && <TrialNote trials={trials} trialNumber={trialNumber} />}
                        </span>
                      </TableCell>
                      <TableCell className="num text-right">{value}</TableCell>
                      <TableCell className="num">
                        {from} to {to}
                      </TableCell>
                      <TableCell>
                        <IntervalChart
                          low={low}
                          high={high}
                          estimate={estimate}
                          label={`${metricLabel(key)}: estimate ${value}, ${level} interval ${from} to ${to}`}
                        />
                      </TableCell>
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table>
          </div>
          <p className="text-sm">
            An interval that contains zero means the history is too short or too noisy to tell the result from no return at all: it could
            be luck. {zeroSentence(bootstrap)}
          </p>
        </>
      )}
    </section>
  )
}
