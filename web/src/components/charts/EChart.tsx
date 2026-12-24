import { BarChart, HeatmapChart, LineChart } from 'echarts/charts'
import {
  CalendarComponent,
  DataZoomComponent,
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  TooltipComponent,
  VisualMapComponent,
} from 'echarts/components'
import { type EChartsCoreOption, type EChartsType, init, use as installEcharts } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { useEffect, useRef } from 'react'

import { cn } from '@/lib/utils'

// Only the pieces the app draws are bundled (tree-shaken echarts).
installEcharts([
  LineChart,
  BarChart,
  HeatmapChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  VisualMapComponent,
  DataZoomComponent,
  MarkLineComponent,
  CalendarComponent,
  CanvasRenderer,
])

interface EChartProps {
  option: EChartsCoreOption
  /** Accessible name: charts are images to assistive technology. */
  label: string
  className?: string
  /** Height in pixels, when it depends on the data (otherwise use ``className``). */
  height?: number
  /** Called when a data item is clicked. */
  onClick?: (params: { data?: unknown }) => void
}

/** A responsive echarts canvas. Build ``option`` with the pure builders in ``options.ts``. */
export function EChart({ option, label, className, height, onClick }: EChartProps) {
  const ref = useRef<HTMLDivElement>(null)
  const chart = useRef<EChartsType | null>(null)

  useEffect(() => {
    const element = ref.current
    if (!element) return
    const instance = init(element, null, { renderer: 'canvas' })
    chart.current = instance
    const observer = new ResizeObserver(() => instance.resize())
    observer.observe(element)
    return () => {
      observer.disconnect()
      instance.dispose()
      chart.current = null
    }
  }, [])

  useEffect(() => {
    chart.current?.setOption(option, { notMerge: true })
  }, [option])

  useEffect(() => {
    const instance = chart.current
    if (!instance || !onClick) return
    instance.on('click', onClick)
    return () => {
      // The mount effect's cleanup runs first and may already have disposed the chart.
      if (!instance.isDisposed()) instance.off('click', onClick)
    }
  }, [onClick])

  return <div ref={ref} role="img" aria-label={label} data-chart="echarts" className={cn('h-64 w-full', className)} style={height ? { height } : undefined} />
}
