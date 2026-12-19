import {
  CandlestickSeries,
  ColorType,
  HistogramSeries,
  type IChartApi,
  LineSeries,
  createChart,
  createSeriesMarkers,
} from 'lightweight-charts'
import { useEffect, useRef } from 'react'

import type { SymbolChart } from '@/api/generated/model'
import { useChartTheme } from '@/components/charts/chartTheme'
import { buildPriceData } from '@/components/charts/priceData'
import { cn } from '@/lib/utils'

interface PriceChartProps {
  chart: SymbolChart
  className?: string
}

/**
 * Candles, volume, buy/sell markers and the strategy's indicator lines.
 * Price-scale indicators share the candles' pane; others get a pane below.
 */
export function PriceChart({ chart, className }: PriceChartProps) {
  const ref = useRef<HTMLDivElement>(null)
  const theme = useChartTheme()

  useEffect(() => {
    const element = ref.current
    if (!element) return
    const data = buildPriceData(chart, theme)
    const api: IChartApi = createChart(element, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: 'transparent' },
        textColor: theme.muted,
        fontFamily: getComputedStyle(element).fontFamily,
      },
      grid: { vertLines: { color: theme.grid }, horzLines: { color: theme.grid } },
      rightPriceScale: { borderColor: theme.grid },
      timeScale: { borderColor: theme.grid },
    })
    const candles = api.addSeries(CandlestickSeries, {
      upColor: theme.up,
      downColor: theme.down,
      wickUpColor: theme.up,
      wickDownColor: theme.down,
      borderVisible: false,
    })
    candles.setData(data.candles)
    createSeriesMarkers(candles, data.markers)

    const volume = api.addSeries(HistogramSeries, { priceScaleId: 'volume', priceFormat: { type: 'volume' }, color: theme.grid })
    volume.priceScale().applyOptions({ scaleMargins: { top: 0.8, bottom: 0 } })
    volume.setData(data.volume)

    data.lines.forEach((ind, i) => {
      const pane = ind.pane === 'price' ? 0 : 1
      const series = api.addSeries(
        LineSeries,
        { color: theme.series[i % theme.series.length], lineWidth: 1, title: ind.name, priceLineVisible: false, lastValueVisible: false },
        pane,
      )
      series.setData(ind.points)
    })
    api.timeScale().fitContent()
    return () => api.remove()
  }, [chart, theme])

  return <div ref={ref} role="img" aria-label={`${chart.symbol} price chart with trades`} className={cn('h-[28rem] w-full', className)} />
}
