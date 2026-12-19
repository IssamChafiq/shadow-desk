import type { Metrics } from '@/api/generated/model'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { formatMetric, metricLabel } from '@/features/runs/metricFormat'
import { cn } from '@/lib/utils'

const HEADLINE = ['total_return', 'cagr', 'volatility', 'sharpe', 'sortino', 'max_drawdown', 'calmar', 'psr', 'turnover', 'hit_rate', 'trades'] as const

// Trading-activity metrics of a buy-and-hold benchmark say nothing useful.
const NO_BENCHMARK = new Set<string>(['trades', 'turnover', 'hit_rate'])

interface MetricsStripProps {
  metrics: Metrics
  benchmark?: { symbol: string; metrics: Metrics } | null
  definitions: Record<string, string>
  trialCount: number
}

function tone(key: string, value: number | null | undefined): string {
  if (value == null) return ''
  if (key === 'total_return' || key === 'cagr') return value > 0 ? 'text-pnl-up' : value < 0 ? 'text-pnl-down' : ''
  if (key === 'max_drawdown') return 'text-pnl-down'
  return ''
}

/** Headline metrics with their definitions on hover; the benchmark's value sits underneath. */
export function MetricsStrip({ metrics, benchmark, definitions, trialCount }: MetricsStripProps) {
  return (
    <dl aria-label="Metrics" className="grid grid-cols-[repeat(auto-fill,minmax(9rem,1fr))] gap-px overflow-hidden rounded-md border bg-border">
      {HEADLINE.map((key) => {
        const value = metrics[key] as number | null | undefined
        const bench = benchmark?.metrics[key] as number | null | undefined
        return (
          <div key={key} className="bg-card px-3 py-2">
            <Tooltip>
              <TooltipTrigger asChild>
                <dt className="w-fit cursor-help text-xs text-muted-foreground underline decoration-dotted underline-offset-2">{metricLabel(key)}</dt>
              </TooltipTrigger>
              <TooltipContent className="max-w-xs">{definitions[key] ?? metricLabel(key)}</TooltipContent>
            </Tooltip>
            <dd className={cn('mt-0.5 font-mono text-base font-semibold whitespace-nowrap tabular-nums', tone(key, value))}>{formatMetric(key, value)}</dd>
            {key === 'sharpe' && <dd className="text-[11px] text-muted-foreground">trial #{trialCount} in family</dd>}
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
