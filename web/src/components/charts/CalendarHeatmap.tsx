import { useCallback, useMemo } from 'react'

import { useChartTheme } from '@/components/charts/chartTheme'
import { EChart } from '@/components/charts/EChart'
import { calendarHeight, type DailyPnlPoint, dailyPnlCalendarOption } from '@/components/charts/options'

interface CalendarHeatmapProps {
  points: DailyPnlPoint[]
  /** Accessible name of the chart. */
  label: string
  /** Session outlined as picked. */
  selected?: string | null
  /** Called with the session date (YYYY-MM-DD) of the clicked cell. */
  onSelect: (date: string) => void
}

/** Daily profit and loss as a calendar, one row of weeks per year. */
export function CalendarHeatmap({ points, label, selected, onSelect }: CalendarHeatmapProps) {
  const theme = useChartTheme()
  const option = useMemo(() => dailyPnlCalendarOption(theme, points, selected), [theme, points, selected])
  const onClick = useCallback(
    ({ data }: { data?: unknown }) => {
      const date = (data as { value?: unknown[] } | undefined)?.value?.[0]
      if (typeof date === 'string') onSelect(date)
    },
    [onSelect],
  )
  return <EChart option={option} label={label} height={calendarHeight(points)} onClick={onClick} />
}
