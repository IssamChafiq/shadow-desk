import { useMemo } from 'react'

import { useGetPaperEquity } from '@/api/generated/endpoints/paper/paper'
import { useChartTheme } from '@/components/charts/chartTheme'
import { EChart } from '@/components/charts/EChart'
import { paperEquityOption } from '@/components/charts/options'
import { Skeleton } from '@/components/ui/skeleton'

/** The account's equity at every journaled close, backfilled history apart from live sessions. */
export function PaperEquityChart({ accountId, name }: { accountId: string; name: string }) {
  const theme = useChartTheme()
  const query = useGetPaperEquity(accountId)
  const points = query.data?.status === 200 ? query.data.data.points : undefined
  const option = useMemo(() => (points?.length ? paperEquityOption(theme, points) : null), [theme, points])

  if (query.isError || (query.data && query.data.status !== 200)) {
    return (
      <p role="alert" className="text-destructive">
        The equity curve could not be loaded.
      </p>
    )
  }
  if (!points) return <Skeleton className="h-64 w-full" />
  if (!option) return <p className="text-muted-foreground">No sessions yet. The equity curve starts with the first one.</p>
  return <EChart option={option} label={`Equity of ${name}`} />
}
