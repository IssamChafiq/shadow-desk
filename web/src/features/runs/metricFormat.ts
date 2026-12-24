import { formatInteger, formatMoney, formatPercent, formatRatio, formatSignedPercent } from '@/lib/format'

export type MetricKind = 'percent' | 'signedPercent' | 'ratio' | 'integer' | 'money' | 'sessions' | 'multiple'

export interface MetricFormat {
  label: string
  kind: MetricKind
}

/** Display of every metric the API returns (fractions are shown as percentages). */
export const METRIC_FORMATS: Record<string, MetricFormat> = {
  total_return: { label: 'Total return', kind: 'signedPercent' },
  cagr: { label: 'CAGR', kind: 'signedPercent' },
  volatility: { label: 'Volatility', kind: 'percent' },
  sharpe: { label: 'Sharpe', kind: 'ratio' },
  sortino: { label: 'Sortino', kind: 'ratio' },
  calmar: { label: 'Calmar', kind: 'ratio' },
  psr: { label: 'PSR', kind: 'percent' },
  dsr: { label: 'DSR', kind: 'percent' },
  max_drawdown: { label: 'Max drawdown', kind: 'percent' },
  max_drawdown_duration: { label: 'Longest drawdown', kind: 'sessions' },
  time_under_water: { label: 'Time under water', kind: 'percent' },
  ulcer_index: { label: 'Ulcer index', kind: 'percent' },
  turnover: { label: 'Turnover', kind: 'multiple' },
  avg_holding_period: { label: 'Avg holding', kind: 'sessions' },
  exposure_gross: { label: 'Gross exposure', kind: 'percent' },
  exposure_net: { label: 'Net exposure', kind: 'percent' },
  hit_rate: { label: 'Hit rate', kind: 'percent' },
  profit_factor: { label: 'Profit factor', kind: 'ratio' },
  avg_win: { label: 'Avg win', kind: 'money' },
  avg_loss: { label: 'Avg loss', kind: 'money' },
  skewness: { label: 'Skewness', kind: 'ratio' },
  kurtosis: { label: 'Excess kurtosis', kind: 'ratio' },
  beta: { label: 'Beta', kind: 'ratio' },
  correlation: { label: 'Correlation', kind: 'ratio' },
  alpha: { label: 'Alpha', kind: 'signedPercent' },
  tracking_error: { label: 'Tracking error', kind: 'percent' },
  information_ratio: { label: 'Information ratio', kind: 'ratio' },
  cost_drag: { label: 'Cost drag', kind: 'percent' },
  trades: { label: 'Trades', kind: 'integer' },
  round_trips: { label: 'Round trips', kind: 'integer' },
}

/**
 * Help for the DSR, which the API does not list with the run's stored metrics: it is
 * computed when read, because every later trial of the family lowers it.
 */
export const DSR_DEFINITION =
  'Deflated Sharpe Ratio (Bailey & Lopez de Prado 2014): probability that the true Sharpe is above the best Sharpe expected by luck alone ' +
  'among the N configurations tried so far in the research family. ' +
  'DSR = Φ((SR − SR0) × √(n − 1) / √(1 − g3 × SR + (g4 − 1) / 4 × SR²)), ' +
  'with SR0 = √V × ((1 − γ) × Φ⁻¹(1 − 1/N) + γ × Φ⁻¹(1 − 1/(N × e))). ' +
  'SR is the daily (not annualised) Sharpe of the run, n its number of daily returns, g3 and g4 their skewness and kurtosis (3 for a normal distribution), ' +
  "V the variance of the trials' daily Sharpes, Φ the normal distribution function and γ = 0.5772. " +
  'SR0 is 0 with one trial, so the DSR then equals the PSR. n/a when it cannot be computed.'

export function formatMetric(key: string, value: number | null | undefined): string {
  if (key === 'dsr') {
    if (value == null) return 'n/a'
    // A probability is never rounded up to certainty.
    return value < 1 && value > 0.999 ? '>99.9 %' : formatPercent(value, 1)
  }
  const kind = METRIC_FORMATS[key]?.kind ?? 'ratio'
  switch (kind) {
    case 'percent':
      return formatPercent(value)
    case 'signedPercent':
      return formatSignedPercent(value)
    case 'integer':
      return formatInteger(value)
    case 'money':
      return formatMoney(value)
    case 'sessions':
      return value == null ? '—' : `${formatInteger(value)} sessions`
    case 'multiple':
      return value == null ? '—' : `${formatRatio(value)}× / y`
    default:
      return formatRatio(value)
  }
}

export function metricLabel(key: string): string {
  return METRIC_FORMATS[key]?.label ?? key
}

/**
 * Indexes of the best value in a row, by the metric's direction.
 * Ties are all best; ``neutral`` metrics and rows with fewer than two values have none.
 */
export function bestIndexes(values: (number | null | undefined)[], direction: string): number[] {
  if (direction !== 'higher' && direction !== 'lower') return []
  const known = values.map((v, i) => [v, i] as const).filter((p): p is readonly [number, number] => p[0] != null && Number.isFinite(p[0]))
  if (known.length < 2) return []
  const best = direction === 'higher' ? Math.max(...known.map((p) => p[0])) : Math.min(...known.map((p) => p[0]))
  if (known.every((p) => p[0] === best)) return []
  return known.filter((p) => p[0] === best).map((p) => p[1])
}
