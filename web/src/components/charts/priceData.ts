import type { CandlestickData, HistogramData, LineData, SeriesMarker, Time, WhitespaceData } from 'lightweight-charts'

import type { SymbolChart } from '@/api/generated/model'
import type { ChartTheme } from '@/components/charts/chartTheme'
import { formatMoney, formatNumber } from '@/lib/format'

/** Above this many fills, markers are arrows without text. */
export const MAX_LABELLED_MARKERS = 12

export interface PriceData {
  candles: (CandlestickData<Time> | WhitespaceData<Time>)[]
  volume: HistogramData<Time>[]
  markers: SeriesMarker<Time>[]
  lines: { name: string; pane: string; points: (LineData<Time> | WhitespaceData<Time>)[] }[]
}

/** Turn the API's symbol chart into lightweight-charts series (pure, unit-tested). */
export function buildPriceData(chart: SymbolChart, theme: Pick<ChartTheme, 'up' | 'down' | 'grid'>): PriceData {
  const candles = chart.candles.map((c) =>
    c.open == null || c.high == null || c.low == null || c.close == null
      ? { time: c.session }
      : { time: c.session, open: c.open, high: c.high, low: c.low, close: c.close },
  )
  const volume = chart.candles
    .filter((c) => c.volume != null)
    .map((c) => ({ time: c.session, value: c.volume ?? 0, color: theme.grid }))
  // Labels are readable only when trades are sparse; the Trades tab lists every fill anyway.
  const labelled = chart.trades.length <= MAX_LABELLED_MARKERS
  const markers: SeriesMarker<Time>[] = [...chart.trades]
    .sort((a, b) => a.session.localeCompare(b.session))
    .map((t) => {
      const buy = t.side === 'buy'
      return {
        time: t.session,
        position: buy ? 'belowBar' : 'aboveBar',
        shape: buy ? 'arrowUp' : 'arrowDown',
        color: buy ? theme.up : theme.down,
        ...(labelled ? { text: `${buy ? 'B' : 'S'} ${formatNumber(t.quantity, 4)} @ ${formatMoney(t.fill_price)}` } : {}),
      }
    })
  const lines = chart.indicators.map((ind) => ({
    name: ind.name,
    pane: ind.pane,
    points: chart.candles.map((c, i) => {
      const value = ind.values[i]
      return value == null ? { time: c.session } : { time: c.session, value }
    }),
  }))
  return { candles, volume, markers, lines }
}
