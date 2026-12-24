/**
 * Pure builders from API series to echarts options. No DOM here, so they are unit-tested.
 *
 * Sessions are a category axis: trading days sit side by side with no weekend gaps,
 * and the tooltip shows the exact session date.
 */
import type { EChartsCoreOption } from 'echarts/core'

import type { ChartTheme } from '@/components/charts/chartTheme'
import { formatMoney, formatPercent, formatRatio, formatSignedMoney, formatSignedPercent } from '@/lib/format'

type Value = number | null | undefined
type Formatter = (value: unknown) => string

const asNumber = (value: unknown): number | null => (typeof value === 'number' && Number.isFinite(value) ? value : null)
const pct: Formatter = (v) => formatPercent(asNumber(v))
const ratio: Formatter = (v) => formatRatio(asNumber(v))
const moneyFmt: Formatter = (v) => formatMoney(asNumber(v))

function base(theme: ChartTheme, sessions: string[]): EChartsCoreOption {
  return {
    animation: false,
    textStyle: { color: theme.text, fontFamily: 'inherit' },
    grid: { left: 64, right: 24, top: 32, bottom: 56 },
    tooltip: {
      trigger: 'axis',
      backgroundColor: theme.dark ? '#171717' : '#ffffff',
      borderColor: theme.grid,
      textStyle: { color: theme.text, fontSize: 12 },
    },
    legend: { top: 0, textStyle: { color: theme.muted } },
    xAxis: {
      type: 'category',
      data: sessions,
      boundaryGap: false,
      axisLine: { lineStyle: { color: theme.grid } },
      axisLabel: { color: theme.muted },
    },
    dataZoom: [
      { type: 'inside' },
      { type: 'slider', height: 18, bottom: 8, borderColor: theme.grid, textStyle: { color: theme.muted } },
    ],
  }
}

function valueAxis(theme: ChartTheme, formatter: Formatter, extra: Record<string, unknown> = {}) {
  return {
    type: 'value',
    scale: true,
    axisLabel: { color: theme.muted, formatter },
    splitLine: { lineStyle: { color: theme.grid } },
    ...extra,
  }
}

function line(name: string, data: Value[], color: string, extra: Record<string, unknown> = {}) {
  return {
    name,
    type: 'line',
    data: data.map((v) => (v == null ? null : v)),
    showSymbol: false,
    sampling: 'lttb',
    lineStyle: { width: 1.5, color },
    itemStyle: { color },
    connectNulls: false,
    ...extra,
  }
}

/** Account equity against the benchmark's buy-and-hold equity, in currency. */
export function equityOption(
  theme: ChartTheme,
  sessions: string[],
  equity: number[],
  benchmark: Value[] | null,
  benchmarkLabel: string | null,
  logScale: boolean,
): EChartsCoreOption {
  const series = [line('Strategy', equity, theme.series[0]!)]
  if (benchmark && benchmark.some((v) => v != null)) {
    series.push(line(benchmarkLabel ?? 'Benchmark', benchmark, theme.benchmark, { lineStyle: { width: 1, color: theme.benchmark, type: 'dashed' } }))
  }
  return {
    ...base(theme, sessions),
    tooltip: { ...(base(theme, sessions).tooltip as object), valueFormatter: moneyFmt },
    yAxis: valueAxis(theme, (v) => formatMoney(asNumber(v)).replace(/\.00$/, ''), logScale ? { type: 'log', logBase: 10 } : {}),
    series,
  }
}

/** Underwater curve: how far below its previous peak the account is, every session. */
export function drawdownOption(
  theme: ChartTheme,
  sessions: string[],
  drawdown: number[],
  benchmark: Value[] | null,
  benchmarkLabel: string | null,
): EChartsCoreOption {
  const series = [line('Strategy', drawdown, theme.down, { areaStyle: { color: theme.down, opacity: 0.25 } })]
  if (benchmark && benchmark.some((v) => v != null)) {
    series.push(line(benchmarkLabel ?? 'Benchmark', benchmark, theme.benchmark, { lineStyle: { width: 1, color: theme.benchmark, type: 'dashed' } }))
  }
  return {
    ...base(theme, sessions),
    tooltip: { ...(base(theme, sessions).tooltip as object), valueFormatter: pct },
    yAxis: valueAxis(theme, (v) => formatPercent(asNumber(v), 0), { max: 0 }),
    series,
  }
}

export const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

export interface PeriodValue {
  year: number
  month?: number | null
  value: number
}

/** Heatmap cells ``[column, row, value]``: 12 month columns plus a "Year" column. */
export function monthlyCells(monthly: PeriodValue[], yearly: PeriodValue[]): { years: string[]; cells: [number, number, number][] } {
  const years = [...new Set([...monthly, ...yearly].map((p) => p.year))].sort((a, b) => a - b)
  const row = new Map(years.map((y, i) => [y, i]))
  const cells: [number, number, number][] = []
  for (const p of monthly) if (p.month != null) cells.push([p.month - 1, row.get(p.year)!, p.value])
  for (const p of yearly) cells.push([12, row.get(p.year)!, p.value])
  return { years: years.map(String), cells }
}

/** Monthly returns grid (green up, red down), with the compounded year in the last column. */
export function monthlyHeatmapOption(theme: ChartTheme, monthly: PeriodValue[], yearly: PeriodValue[]): EChartsCoreOption {
  const { years, cells } = monthlyCells(monthly, yearly)
  const extreme = Math.max(0.01, ...cells.filter((c) => c[0] < 12).map((c) => Math.abs(c[2])))
  return {
    animation: false,
    textStyle: { color: theme.text, fontFamily: 'inherit' },
    grid: { left: 56, right: 16, top: 8, bottom: 56 },
    tooltip: {
      backgroundColor: theme.dark ? '#171717' : '#ffffff',
      borderColor: theme.grid,
      textStyle: { color: theme.text, fontSize: 12 },
      formatter: (params: { value: [number, number, number] }) => {
        const [col, rowIndex, value] = params.value
        const when = col === 12 ? `${years[rowIndex]} (year)` : `${MONTHS[col]} ${years[rowIndex]}`
        return `${when}: ${formatSignedPercent(value)}`
      },
    },
    xAxis: { type: 'category', data: [...MONTHS, 'Year'], axisLabel: { color: theme.muted }, splitArea: { show: false } },
    yAxis: { type: 'category', data: years, inverse: true, axisLabel: { color: theme.muted } },
    visualMap: {
      min: -extreme,
      max: extreme,
      calculable: false,
      orient: 'horizontal',
      left: 'center',
      bottom: 4,
      itemHeight: 120,
      inRange: { color: [theme.down, theme.dark ? '#262626' : '#f5f5f5', theme.up] },
      textStyle: { color: theme.muted },
      formatter: (v: unknown) => formatPercent(asNumber(v), 0),
    },
    series: [
      {
        type: 'heatmap',
        data: cells,
        label: { show: years.length <= 25, color: theme.text, fontSize: 10, formatter: (p: { value: [number, number, number] }) => (p.value[2] * 100).toFixed(1) },
        itemStyle: { borderColor: theme.dark ? '#0a0a0a' : '#ffffff', borderWidth: 1 },
      },
    ],
  }
}

/** Rolling one-year Sharpe (left axis) and volatility (right axis). */
export function rollingOption(theme: ChartTheme, sessions: string[], sharpe: Value[], volatility: Value[]): EChartsCoreOption {
  return {
    ...base(theme, sessions),
    tooltip: {
      ...(base(theme, sessions).tooltip as object),
      formatter: (params: { seriesName: string; value: unknown; axisValue: string }[]) =>
        [params[0]?.axisValue ?? '', ...params.map((p) => `${p.seriesName}: ${p.seriesName.startsWith('Sharpe') ? ratio(p.value) : pct(p.value)}`)].join('<br/>'),
    },
    yAxis: [valueAxis(theme, ratio), valueAxis(theme, (v) => formatPercent(asNumber(v), 1), { splitLine: { show: false } })],
    series: [
      line('Sharpe (1 y)', sharpe, theme.series[0]!, { markLine: { silent: true, symbol: 'none', data: [{ yAxis: 0 }], lineStyle: { color: theme.muted, type: 'dotted' }, label: { show: false } } }),
      line('Volatility (1 y)', volatility, theme.series[1]!, { yAxisIndex: 1 }),
    ],
  }
}

/** Gross and net exposure as a share of equity. */
export function exposureOption(theme: ChartTheme, sessions: string[], gross: number[], net: number[]): EChartsCoreOption {
  return {
    ...base(theme, sessions),
    tooltip: { ...(base(theme, sessions).tooltip as object), valueFormatter: pct },
    yAxis: valueAxis(theme, (v) => formatPercent(asNumber(v), 0)),
    series: [
      line('Gross', gross, theme.series[0]!, { areaStyle: { opacity: 0.15, color: theme.series[0] } }),
      line('Net', net, theme.series[2]!),
    ],
  }
}

/** Commissions and slippage paid so far, as a share of the initial capital. */
export function costOption(theme: ChartTheme, sessions: string[], share: number[]): EChartsCoreOption {
  return {
    ...base(theme, sessions),
    tooltip: { ...(base(theme, sessions).tooltip as object), valueFormatter: (v: unknown) => formatPercent(asNumber(v), 3) },
    yAxis: valueAxis(theme, (v) => formatPercent(asNumber(v), 1)),
    series: [line('Cumulative costs', share, theme.down, { areaStyle: { opacity: 0.15, color: theme.down } })],
  }
}

/** Several runs' curves on one chart (Compare). ``values`` are fractions or growth of 1. */
export function overlayOption(
  theme: ChartTheme,
  sessions: string[],
  labels: string[],
  values: number[][],
  kind: 'growth' | 'drawdown',
): EChartsCoreOption {
  const fmt = kind === 'growth' ? ratio : pct
  return {
    ...base(theme, sessions),
    tooltip: { ...(base(theme, sessions).tooltip as object), valueFormatter: kind === 'growth' ? (v: unknown) => `× ${ratio(v)}` : fmt },
    yAxis: valueAxis(theme, kind === 'growth' ? ratio : (v) => formatPercent(asNumber(v), 0), kind === 'drawdown' ? { max: 0 } : {}),
    series: labels.map((label, i) => line(label, values[i] ?? [], theme.series[i % theme.series.length]!)),
  }
}

/** Correlation matrix of daily returns (Compare). */
export function correlationOption(theme: ChartTheme, labels: string[], matrix: (number | null)[][]): EChartsCoreOption {
  const cells: [number, number, number | null][] = []
  matrix.forEach((row, i) => row.forEach((v, j) => cells.push([j, i, v])))
  return {
    animation: false,
    textStyle: { color: theme.text, fontFamily: 'inherit' },
    grid: { left: 140, right: 16, top: 8, bottom: 72 },
    tooltip: {
      backgroundColor: theme.dark ? '#171717' : '#ffffff',
      borderColor: theme.grid,
      textStyle: { color: theme.text, fontSize: 12 },
      formatter: (p: { value: [number, number, number | null] }) => `${labels[p.value[1]]} × ${labels[p.value[0]]}: ${ratio(p.value[2])}`,
    },
    xAxis: { type: 'category', data: labels, axisLabel: { color: theme.muted, rotate: 20 } },
    yAxis: { type: 'category', data: labels, inverse: true, axisLabel: { color: theme.muted } },
    visualMap: {
      min: -1,
      max: 1,
      orient: 'horizontal',
      left: 'center',
      bottom: 0,
      itemHeight: 120,
      inRange: { color: [theme.series[0]!, theme.dark ? '#262626' : '#f5f5f5', theme.series[5]!] },
      textStyle: { color: theme.muted },
    },
    series: [{ type: 'heatmap', data: cells, label: { show: true, color: theme.text, formatter: (p: { value: [number, number, number | null] }) => ratio(p.value[2]) } }],
  }
}

/** Gross exposure each sleeve contributes after the ensemble, stacked (Run detail, Stack tab). */
export function sleeveExposureOption(theme: ChartTheme, sessions: string[], labels: string[], values: Value[][]): EChartsCoreOption {
  return {
    ...base(theme, sessions),
    tooltip: { ...(base(theme, sessions).tooltip as object), valueFormatter: pct },
    yAxis: valueAxis(theme, (v) => formatPercent(asNumber(v), 0), { min: 0 }),
    series: labels.map((label, i) => {
      const color = theme.series[i % theme.series.length]!
      return line(label, values[i] ?? [], color, { stack: 'sleeves', areaStyle: { opacity: 0.35, color } })
    }),
  }
}

/** Overlay multipliers and states over time (vol-target scale, regime share on, brake). */
export function overlayStateOption(theme: ChartTheme, sessions: string[], labels: string[], values: Value[][]): EChartsCoreOption {
  return {
    ...base(theme, sessions),
    tooltip: { ...(base(theme, sessions).tooltip as object), valueFormatter: ratio },
    yAxis: valueAxis(theme, ratio),
    series: labels.map((label, i) => line(label, values[i] ?? [], theme.series[i % theme.series.length]!, { step: label.endsWith('on') ? 'end' : undefined })),
  }
}

export interface PaperEquityPoint {
  session: string
  equity: number
  backfilled: boolean
}

/**
 * A paper account's equity, split by how each session was computed: backfilled (dashed, grey) is
 * history replayed after the fact, live (solid) was recorded on its own evening.
 *
 * Each consecutive stretch is its own series that starts at the previous stretch's last point, so
 * the line has no gap and the step into a session is drawn in that session's style.
 */
export function paperEquityOption(
  theme: ChartTheme,
  points: PaperEquityPoint[],
  /** Draws a sparkline instead: no axes or legend, live sessions in this colour. */
  sparkline?: string,
): EChartsCoreOption {
  const sessions = points.map((p) => p.session)
  const stretches: { backfilled: boolean; data: (number | null)[] }[] = []
  points.forEach((point, i) => {
    let current = stretches.at(-1)
    if (!current || current.backfilled !== point.backfilled) {
      current = { backfilled: point.backfilled, data: points.map(() => null) }
      if (i > 0) current.data[i - 1] = points[i - 1]!.equity
      stretches.push(current)
    }
    current.data[i] = point.equity
  })
  const series = stretches.map(({ backfilled, data }) => {
    const color = backfilled ? theme.muted : (sparkline ?? theme.series[0]!)
    return line(backfilled ? 'Backfilled' : 'Live', data, color, {
      lineStyle: { width: 1.5, color, type: backfilled ? 'dashed' : 'solid' },
      // A lone point has no line to draw, so it needs a symbol.
      showSymbol: points.length === 1,
      // Downsampling could drop the shared point and open a gap.
      sampling: undefined,
    })
  })
  return {
    ...base(theme, sessions),
    legend: { top: 0, textStyle: { color: theme.muted }, data: [...new Set(series.map((s) => s.name))] },
    tooltip: {
      ...(base(theme, sessions).tooltip as object),
      // Read the point itself: a shared point appears in two series and would be listed twice.
      formatter: (params: { dataIndex: number }[]) => {
        const point = points[params[0]?.dataIndex ?? -1]
        if (!point) return ''
        return `${point.session}<br/>${point.backfilled ? 'Backfilled' : 'Live'}: ${formatMoney(point.equity)}`
      },
    },
    yAxis: valueAxis(theme, (v) => formatMoney(asNumber(v)).replace(/\.00$/, '')),
    series,
    ...(sparkline && {
      grid: { left: 4, right: 4, top: 4, bottom: 4 },
      legend: { show: false },
      dataZoom: [],
      xAxis: { type: 'category', data: sessions, boundaryGap: false, show: false },
      yAxis: { type: 'value', scale: true, show: false },
    }),
  }
}

export interface DailyPnlPoint {
  session: string
  daily_pnl: number
  daily_return: number
  revision: number
  backfilled: boolean
}

/** Layout of the calendar heatmap, in pixels: one block of seven week-day rows per year. */
const CALENDAR = { top: 28, cell: 16, gap: 40, legend: 40 }
const CALENDAR_ROW = 7 * CALENDAR.cell + CALENDAR.gap

function calendarYears(points: DailyPnlPoint[]): string[] {
  return [...new Set(points.map((p) => p.session.slice(0, 4)))].sort()
}

/** Height the calendar heatmap needs for these sessions. */
export function calendarHeight(points: DailyPnlPoint[]): number {
  return CALENDAR.top + calendarYears(points).length * CALENDAR_ROW + CALENDAR.legend
}

/**
 * A paper account's profit and loss on every journaled session, one calendar per year.
 *
 * The colour scale is symmetric around zero, so a gain and a loss of the same size are equally
 * strong and a flat day is neutral. Backfilled sessions (computed after the fact, not on their
 * own evening) have a dashed outline; the selected session has a solid one.
 */
export function dailyPnlCalendarOption(theme: ChartTheme, points: DailyPnlPoint[], selected?: string | null): EChartsCoreOption {
  const years = calendarYears(points)
  const bySession = new Map(points.map((p) => [p.session, p]))
  const extreme = Math.max(0.01, ...points.map((p) => Math.abs(p.daily_pnl)))
  const cell = (p: DailyPnlPoint) => ({
    value: [p.session, p.daily_pnl],
    ...(p.session === selected
      ? { itemStyle: { borderColor: theme.text, borderWidth: 2, borderType: 'solid' } }
      : p.backfilled && { itemStyle: { borderColor: theme.muted, borderWidth: 1, borderType: 'dashed' } }),
  })
  return {
    animation: false,
    textStyle: { color: theme.text, fontFamily: 'inherit' },
    tooltip: {
      backgroundColor: theme.dark ? '#171717' : '#ffffff',
      borderColor: theme.grid,
      textStyle: { color: theme.text, fontSize: 12 },
      formatter: (params: { data?: { value: [string, number] } }) => {
        const point = bySession.get(params.data?.value[0] ?? '')
        if (!point) return ''
        return [
          point.session,
          `P&amp;L: ${formatSignedMoney(point.daily_pnl)}`,
          `Daily return: ${formatSignedPercent(point.daily_return)}`,
          `Revision ${point.revision} · ${point.backfilled ? 'Backfilled' : 'Live'}`,
        ].join('<br/>')
      },
    },
    visualMap: {
      min: -extreme,
      max: extreme,
      calculable: false,
      orient: 'horizontal',
      left: 'center',
      bottom: 4,
      itemHeight: 120,
      inRange: { color: [theme.down, theme.dark ? '#262626' : '#f5f5f5', theme.up] },
      textStyle: { color: theme.muted },
      formatter: (v: unknown) => formatSignedMoney(asNumber(v)),
    },
    calendar: years.map((year, i) => ({
      range: year,
      top: CALENDAR.top + i * CALENDAR_ROW,
      left: 72,
      right: 16,
      cellSize: ['auto', CALENDAR.cell],
      itemStyle: { color: 'transparent', borderColor: theme.grid, borderWidth: 1 },
      splitLine: { lineStyle: { color: theme.muted } },
      yearLabel: { color: theme.muted, margin: 40, fontSize: 14 },
      monthLabel: { color: theme.muted, nameMap: MONTHS },
      dayLabel: { color: theme.muted, firstDay: 1, fontSize: 10 },
    })),
    series: years.map((year, i) => ({
      type: 'heatmap',
      coordinateSystem: 'calendar',
      calendarIndex: i,
      data: points.filter((p) => p.session.startsWith(year)).map(cell),
    })),
  }
}
