/** Pure echarts option of the stitched out-of-sample equity curve. */
import type { EChartsCoreOption } from 'echarts/core'

import type { WalkForwardWindow } from '@/api/generated/model'
import type { ChartTheme } from '@/components/charts/chartTheme'
import { formatMoney } from '@/lib/format'

/** Equity over sessions, with a labelled vertical line where each out-of-sample window starts. */
export function walkForwardCurveOption(theme: ChartTheme, sessions: string[], equity: number[], windows: WalkForwardWindow[]): EChartsCoreOption {
  const format = (value: unknown) => formatMoney(typeof value === 'number' ? value : null)
  const color = theme.series[0]!
  // A category axis cannot place a line on a date it does not have.
  const known = new Set(sessions)
  return {
    animation: false,
    textStyle: { color: theme.text, fontFamily: 'inherit' },
    grid: { left: 96, right: 24, top: 32, bottom: 32 },
    tooltip: {
      trigger: 'axis',
      backgroundColor: theme.dark ? '#171717' : '#ffffff',
      borderColor: theme.grid,
      textStyle: { color: theme.text, fontSize: 12 },
      valueFormatter: format,
    },
    xAxis: { type: 'category', data: sessions, boundaryGap: false, axisLine: { lineStyle: { color: theme.grid } }, axisLabel: { color: theme.muted } },
    yAxis: { type: 'value', scale: true, axisLabel: { color: theme.muted, formatter: format }, splitLine: { lineStyle: { color: theme.grid } } },
    series: [
      {
        name: 'Out-of-sample equity',
        type: 'line',
        data: equity,
        showSymbol: false,
        lineStyle: { width: 1.5, color },
        itemStyle: { color },
        markLine: {
          silent: true,
          symbol: 'none',
          lineStyle: { color: theme.muted, type: 'dashed' },
          label: { show: true, formatter: '{b}', position: 'end', color: theme.text },
          data: windows.filter((w) => known.has(w.out_of_sample_start)).map((w) => ({ name: `W${w.index + 1}`, xAxis: w.out_of_sample_start })),
        },
      },
    ],
  }
}
