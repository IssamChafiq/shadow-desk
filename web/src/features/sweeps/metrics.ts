/** How the numbers of a sweep are labelled, shown and ordered. */
import { formatMetric, metricLabel } from '@/features/runs/metricFormat'
import type { Scalar } from '@/features/validation/axes'
import { formatPercent } from '@/lib/format'

export type PlateauMetric = 'sharpe' | 'dsr' | 'cagr' | 'calmar' | 'max_drawdown'

export const HEATMAP_METRICS: PlateauMetric[] = ['sharpe', 'dsr', 'cagr', 'calmar', 'max_drawdown']

export const sweepMetricLabel = (metric: string): string => (metric === 'dsr' ? 'DSR' : metricLabel(metric))

export function formatSweepMetric(metric: string, value: number | null | undefined): string {
  if (metric !== 'dsr') return formatMetric(metric, value)
  // A probability is never rounded up to certainty.
  if (value != null && value < 1 && value > 0.999) return '>99.9 %'
  return formatPercent(value, 1)
}

/** The number a parameter value stands for (also "5"), or null when it is not one. */
export function asAxisNumber(value: Scalar): number | null {
  if (typeof value === 'boolean' || String(value).trim() === '') return null
  const number = Number(value)
  return Number.isFinite(number) ? number : null
}
