import { useMemo, useState } from 'react'

import { useGetRunAnalytics, useGetRunDrawdown, useGetRunEquity } from '@/api/generated/endpoints/runs/runs'
import type { RunDetail } from '@/api/generated/model'
import { EChart } from '@/components/charts/EChart'
import { useChartTheme } from '@/components/charts/chartTheme'
import { costOption, drawdownOption, equityOption, exposureOption, monthlyHeatmapOption, rollingOption } from '@/components/charts/options'
import { Button } from '@/components/ui/button'
import { ChartCard } from '@/features/runs/detail/ChartCard'
import { TrialNote } from '@/features/validation/TrialNote'
import { formatMoney, formatNumber } from '@/lib/format'

/** Equity, drawdown, monthly returns, rolling risk, exposure and cost drag of one run. */
export function OverviewTab({ run }: { run: RunDetail }) {
  const theme = useChartTheme()
  const [log, setLog] = useState(false)
  const equity = useGetRunEquity(run.run_id)
  const drawdown = useGetRunDrawdown(run.run_id)
  const analytics = useGetRunAnalytics(run.run_id)
  const eq = equity.data?.status === 200 ? equity.data.data : null
  const dd = drawdown.data?.status === 200 ? drawdown.data.data : null
  const an = analytics.data?.status === 200 ? analytics.data.data : null
  const bench = run.benchmark?.symbol ?? null

  const equityChart = useMemo(() => (eq ? equityOption(theme, eq.sessions, eq.equity, eq.benchmark_equity, bench, log) : null), [eq, theme, bench, log])
  const drawdownChart = useMemo(() => (dd ? drawdownOption(theme, dd.sessions, dd.drawdown, dd.benchmark_drawdown, bench) : null), [dd, theme, bench])
  const monthlyChart = useMemo(() => (an ? monthlyHeatmapOption(theme, an.monthly, an.yearly) : null), [an, theme])
  const rollingChart = useMemo(() => (an ? rollingOption(theme, an.sessions, an.rolling_sharpe, an.rolling_volatility) : null), [an, theme])
  const exposureChart = useMemo(() => (an ? exposureOption(theme, an.sessions, an.gross_exposure, an.net_exposure) : null), [an, theme])
  const costChart = useMemo(() => (an ? costOption(theme, an.sessions, an.cost_share_of_initial) : null), [an, theme])
  const years = an ? new Set(an.yearly.map((y) => y.year)).size : 0

  return (
    <div className="grid gap-4 xl:grid-cols-2">
      <div className="xl:col-span-2">
        <ChartCard
          title="Equity vs. benchmark"
          description={bench ? `Account equity after every cost, against buy and hold ${bench} with the same costs.` : 'Account equity after every cost (no benchmark).'}
          loading={equity.isLoading}
          error={equity.isError || equity.data?.status === 404}
          actions={
            <Button variant="outline" size="sm" aria-pressed={log} onClick={() => setLog(!log)}>
              {log ? 'Log scale' : 'Linear scale'}
            </Button>
          }
        >
          {equityChart && <EChart option={equityChart} label="Equity curve against the benchmark" className="h-80" />}
        </ChartCard>
      </div>
      <ChartCard title="Underwater (drawdown)" description="Fall from the previous equity peak at every session." loading={drawdown.isLoading} error={drawdown.isError}>
        {drawdownChart && <EChart option={drawdownChart} label="Drawdown curve" />}
      </ChartCard>
      <ChartCard
        title="Rolling one-year Sharpe and volatility"
        description="Trailing 252 sessions. Stable is better than high in one regime only."
        loading={analytics.isLoading}
        error={analytics.isError}
      >
        {rollingChart && <EChart option={rollingChart} label="Rolling Sharpe ratio and volatility" />}
        <p className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
          Whole run: <TrialNote trials={run.trials} trialNumber={run.assumptions.trial_count} />
        </p>
      </ChartCard>
      <div className="xl:col-span-2">
        <ChartCard title="Monthly returns" description="Compounded within each month; the last column is the whole year." loading={analytics.isLoading} error={analytics.isError}>
          {monthlyChart && <EChart option={monthlyChart} label="Monthly returns heatmap" height={Math.max(160, years * 22 + 80)} />}
        </ChartCard>
      </div>
      <ChartCard title="Exposure" description="Gross: sum of |positions| / equity. Net: longs minus shorts." loading={analytics.isLoading} error={analytics.isError}>
        {exposureChart && <EChart option={exposureChart} label="Gross and net exposure" />}
      </ChartCard>
      <ChartCard
        title="Cost drag"
        description={
          <>
            Commissions {formatMoney(run.costs.commissions)} + slippage {formatMoney(run.costs.slippage)}
            {an?.cost_annual_bps != null && <> · {formatNumber(an.cost_annual_bps, 1)} bps of equity per year</>}
          </>
        }
        loading={analytics.isLoading}
        error={analytics.isError}
      >
        {costChart && <EChart option={costChart} label="Cumulative trading costs" />}
      </ChartCard>
    </div>
  )
}
