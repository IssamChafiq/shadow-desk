import { useMemo } from 'react'

import { useGetRunStack } from '@/api/generated/endpoints/runs/runs'
import type { RunDetail } from '@/api/generated/model'
import { EChart } from '@/components/charts/EChart'
import { useChartTheme } from '@/components/charts/chartTheme'
import { overlayStateOption, sleeveExposureOption } from '@/components/charts/options'
import { ChartCard } from '@/features/runs/detail/ChartCard'
import { formatPercent } from '@/lib/format'

/** Sleeve keys of the trace: ``sleeve.<label>.gross`` (after the ensemble) or ``.raw_gross``. */
function sleeveSeries(series: Record<string, (number | null)[]>) {
  const after = Object.keys(series).filter((k) => /^sleeve\..+\.gross$/.test(k) && !k.endsWith('.raw_gross'))
  const keys = after.length > 0 ? after : Object.keys(series).filter((k) => k.endsWith('.raw_gross'))
  return { labels: keys.map((k) => k.replace(/^sleeve\./, '').replace(/\.(raw_)?gross$/, '')), values: keys.map((k) => series[k]!) }
}

const STATE_KEYS = [/^vol_target\.scale$/, /^regime\..+\.on$/, /^drawdown_brake\.on$/, /^ensemble\..+\.scalar$/]

/** How a composite run built its book: sleeve exposures and overlay states, session by session. */
export function StackTab({ run }: { run: RunDetail }) {
  const theme = useChartTheme()
  const query = useGetRunStack(run.run_id)
  const data = query.data?.status === 200 ? query.data.data : null
  const exposure = useMemo(() => {
    if (!data || data.sessions.length === 0) return null
    const { labels, values } = sleeveSeries(data.series)
    return labels.length ? sleeveExposureOption(theme, data.sessions, labels, values) : null
  }, [data, theme])
  const states = useMemo(() => {
    if (!data || data.sessions.length === 0) return null
    const keys = Object.keys(data.series).filter((k) => STATE_KEYS.some((re) => re.test(k)))
    return keys.length ? overlayStateOption(theme, data.sessions, keys, keys.map((k) => data.series[k]!)) : null
  }, [data, theme])
  const lastScale = data?.series['vol_target.scale']?.at(-1)

  if (query.isLoading) return <p className="text-sm text-muted-foreground">Loading the stack trace…</p>
  if (!data || data.sessions.length === 0) return <p className="text-sm text-muted-foreground">This run has no stack trace (a single strategy without overlays).</p>
  return (
    <div className="grid gap-4">
      <dl className="grid gap-1 text-sm sm:grid-cols-[12rem_1fr]">
        <dt className="text-muted-foreground">Sleeves</dt>
        <dd>{(run.config.sleeves ?? []).map((s) => `${s.strategy} on ${s.universe ? `${s.universe} v${s.universe_version}` : (s.symbols ?? []).join(', ')}`).join(' · ') || run.config.strategy}</dd>
        <dt className="text-muted-foreground">Overlays, in order</dt>
        <dd>{(run.config.overlays ?? []).map((o) => o.id).join(' → ') || 'none'}</dd>
        <dt className="text-muted-foreground">Effective gross cap</dt>
        <dd className="font-mono">{run.config.execution?.gross_cap ?? 1}x</dd>
        {lastScale != null && (
          <>
            <dt className="text-muted-foreground">Last vol-target scale</dt>
            <dd className="font-mono">× {lastScale.toFixed(2)} ({formatPercent(lastScale, 0)} of the unscaled book)</dd>
          </>
        )}
      </dl>
      {exposure && (
        <ChartCard title="Sleeve exposure" description="Gross weight each sleeve contributes to the book after the ensemble, stacked.">
          <EChart option={exposure} label="Stacked gross exposure by sleeve" />
        </ChartCard>
      )}
      {states && (
        <ChartCard title="Overlay states" description="Vol-target scale, share of each sleeve's symbols switched on by the regime gate, ensemble scalars, drawdown brake.">
          <EChart option={states} label="Overlay scales and regime states over time" />
        </ChartCard>
      )}
    </div>
  )
}
