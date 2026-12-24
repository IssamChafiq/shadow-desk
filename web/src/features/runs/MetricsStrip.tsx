import type { Metrics, TrialContext } from '@/api/generated/model'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { DSR_DEFINITION, formatMetric, metricLabel } from '@/features/runs/metricFormat'
import { TrialNote } from '@/features/validation/TrialNote'
import { cn } from '@/lib/utils'

const HEADLINE = ['total_return', 'cagr', 'volatility', 'sharpe', 'sortino', 'max_drawdown', 'calmar', 'psr', 'dsr', 'turnover', 'hit_rate', 'trades'] as const

// Trading-activity metrics of a buy-and-hold benchmark say nothing useful.
const NO_BENCHMARK = new Set<string>(['dsr', 'trades', 'turnover', 'hit_rate'])

interface MetricsStripProps {
  metrics: Metrics
  benchmark?: { symbol: string; metrics: Metrics } | null
  definitions: Record<string, string>
  trials: TrialContext
  /** The count the run had when it was made. */
  trialNumber: number
}

function tone(key: string, value: number | null | undefined): string {
  if (value == null) return ''
  if (key === 'total_return' || key === 'cagr') return value > 0 ? 'text-pnl-up' : value < 0 ? 'text-pnl-down' : ''
  if (key === 'max_drawdown') return 'text-pnl-down'
  return ''
}

/** Headline metrics with their definitions on hover; the benchmark's value sits underneath. */
export function MetricsStrip({ metrics, benchmark, definitions, trials, trialNumber }: MetricsStripProps) {
  return (
    <dl aria-label="Metrics" className="grid grid-cols-[repeat(auto-fill,minmax(9rem,1fr))] gap-px overflow-hidden rounded-md border bg-border">
      {HEADLINE.map((key) => {
        // The DSR is not a stored metric: it comes with the family's trials, as of now.
        const value = key === 'dsr' ? trials.dsr : (metrics[key] as number | null | undefined)
        const help = key === 'dsr' ? DSR_DEFINITION : (definitions[key] ?? metricLabel(key))
        const bench = key === 'dsr' ? undefined : (benchmark?.metrics[key] as number | null | undefined)
        return (
          <div key={key} className={cn('bg-card px-3 py-2', key === 'sharpe' && trials.post_vault && 'col-span-2')}>
            <Tooltip>
              <TooltipTrigger asChild>
                <dt className="w-fit cursor-help text-xs text-muted-foreground underline decoration-dotted underline-offset-2">{metricLabel(key)}</dt>
              </TooltipTrigger>
              <TooltipContent className="max-w-xs">{help}</TooltipContent>
            </Tooltip>
            <dd className={cn('mt-0.5 font-mono text-base font-semibold whitespace-nowrap tabular-nums', tone(key, value))}>{formatMetric(key, value)}</dd>
            {key === 'sharpe' && (
              <dd>
                <TrialNote trials={trials} trialNumber={trialNumber} />
              </dd>
            )}
            {benchmark && !NO_BENCHMARK.has(key) && (
              <dd className="font-mono text-[11px] whitespace-nowrap text-muted-foreground tabular-nums">
                {benchmark.symbol} {formatMetric(key, bench)}
              </dd>
            )}
          </div>
        )
      })}
    </dl>
  )
}
