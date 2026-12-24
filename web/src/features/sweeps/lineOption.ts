/** Pure echarts option of a one-axis sweep. */
import type { EChartsCoreOption } from 'echarts/core'

import type { ChartTheme } from '@/components/charts/chartTheme'
import { formatSweepMetric, type PlateauMetric, sweepMetricLabel } from '@/features/sweeps/metrics'

/** The metric along the parameter; plateau points are larger diamonds. */
export function sweepLineOption(
  theme: ChartTheme,
  axisName: string,
  xValues: string[],
  values: (number | null)[],
  metric: PlateauMetric,
  plateau: ReadonlySet<number>,
): EChartsCoreOption {
  const format = (value: unknown) => formatSweepMetric(metric, typeof value === 'number' ? value : null)
  const color = theme.series[0]!
  return {
    animation: false,
    textStyle: { color: theme.text, fontFamily: 'inherit' },
    grid: { left: 72, right: 24, top: 24, bottom: 48 },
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
        name: sweepMetricLabel(metric),
        type: 'line',
        data: values.map((value, i) => (plateau.has(i) ? { value, symbol: 'diamond', symbolSize: 14 } : value)),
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
