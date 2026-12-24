import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { AppProviders } from '@/AppProviders'
import { CalendarHeatmap } from '@/components/charts/CalendarHeatmap'
import type { ChartTheme } from '@/components/charts/chartTheme'
import { calendarHeight, dailyPnlCalendarOption } from '@/components/charts/options'

// jsdom has no canvas: a button per click target stands in for the cells.
vi.mock('@/components/charts/EChart', () => ({
  EChart: ({ label, onClick }: { label: string; onClick: (p: { data?: unknown }) => void }) => (
    <div role="img" aria-label={label}>
      <button type="button" onClick={() => onClick({ data: { value: ['2024-01-02', 5] } })}>
        cell
      </button>
      <button type="button" onClick={() => onClick({})}>
        blank
      </button>
    </div>
  ),
}))

const theme = { dark: true, text: '#eee', muted: '#999', grid: '#333', up: '#0f0', down: '#f00' } as ChartTheme
const points = [
  { session: '2023-12-29', daily_pnl: -300, daily_return: -0.003, revision: 1, backfilled: true },
  { session: '2024-01-02', daily_pnl: 125.5, daily_return: 0.00125, revision: 2, backfilled: false },
]

interface Built {
  visualMap: { min: number; max: number; inRange: { color: string[] } }
  calendar: { range: string; top: number }[]
  series: { calendarIndex: number; data: { value: [string, number]; itemStyle?: { borderType: string } }[] }[]
  tooltip: { formatter: (p: unknown) => string }
}
const build = (selected?: string) => dailyPnlCalendarOption(theme, points, selected) as unknown as Built

describe('dailyPnlCalendarOption', () => {
  it('centres the diverging scale on zero', () => {
    const { visualMap } = build()
    expect([visualMap.min, visualMap.max]).toEqual([-300, 300])
    expect(visualMap.inRange.color).toEqual(['#f00', '#262626', '#0f0'])
  })

  it('draws one calendar per year', () => {
    const { calendar, series } = build()
    expect(calendar.map((c) => c.range)).toEqual(['2023', '2024'])
    expect(calendar[1]!.top).toBeGreaterThan(calendar[0]!.top)
    expect(series.map((s) => [s.calendarIndex, s.data.map((d) => d.value)])).toEqual([
      [0, [['2023-12-29', -300]]],
      [1, [['2024-01-02', 125.5]]],
    ])
    expect(calendarHeight(points)).toBeGreaterThan(calendarHeight(points.slice(1)))
  })

  it('outlines backfilled and selected sessions', () => {
    const { series } = build('2024-01-02')
    expect(series[0]!.data[0]!.itemStyle?.borderType).toBe('dashed')
    expect(series[1]!.data[0]!.itemStyle?.borderType).toBe('solid')
    expect(build().series[1]!.data[0]!.itemStyle).toBeUndefined()
  })

  it('describes a session in the tooltip', () => {
    const { formatter } = build().tooltip
    expect(formatter({ data: { value: ['2024-01-02', 125.5] } })).toBe(
      '2024-01-02<br/>P&amp;L: +125.50<br/>Daily return: +0.13 %<br/>Revision 2 · Live',
    )
    expect(formatter({ data: { value: ['2023-12-29', -300] } })).toContain('Revision 1 · Backfilled')
    expect(formatter({})).toBe('')
  })
})

describe('CalendarHeatmap', () => {
  it('reports the date of a clicked cell and ignores clicks without one', async () => {
    const onSelect = vi.fn<(date: string) => void>()
    const user = userEvent.setup()
    render(
      <AppProviders>
        <CalendarHeatmap points={points} label="Daily P&L" onSelect={onSelect} />
      </AppProviders>,
    )
    await user.click(screen.getByRole('button', { name: 'blank' }))
    expect(onSelect).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'cell' }))
    expect(onSelect).toHaveBeenCalledExactlyOnceWith('2024-01-02')
  })
})
