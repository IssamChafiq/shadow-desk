/** Pure echarts option of a sensitivity line: Sharpe against a cost factor or a later start. */
import type { EChartsCoreOption } from 'echarts/core'

import type { ChartTheme } from '@/components/charts/chartTheme'
import { formatRatio } from '@/lib/format'

/** A point without a Sharpe leaves a gap, never a line drawn across it. */
export function sensitivityOption(theme: ChartTheme, axisName: string, xValues: string[], sharpes: (number | null)[]): EChartsCoreOption {
  const format = (value: unknown) => formatRatio(typeof value === 'number' ? value : null)
  const color = theme.series[0]!
  return {
    animation: false,
    textStyle: { color: theme.text, fontFamily: 'inherit' },
    grid: { left: 56, right: 24, top: 24, bottom: 48 },
    tooltip: {
      trigger: 'axis',
      backgroundColor: theme.dark ? '#171717' : '#ffffff',
      borderColor: theme.grid,
      textStyle: { color: theme.text, fontSize: 12 },
      valueFormatter: format,
    },
    xAxis: {
      type: 'category',
      name: axisName,
      nameLocation: 'middle',
      nameGap: 30,
      data: xValues,
      axisLine: { lineStyle: { color: theme.grid } },
      axisLabel: { color: theme.muted },
    },
    yAxis: { type: 'value', scale: true, axisLabel: { color: theme.muted, formatter: format }, splitLine: { lineStyle: { color: theme.grid } } },
    series: [
      {
        name: 'Sharpe',
        type: 'line',
        data: sharpes,
        symbol: 'circle',
        symbolSize: 6,
        showSymbol: true,
        connectNulls: false,
        lineStyle: { width: 1.5, color },
        itemStyle: { color },
      },
    ],
  }
}
