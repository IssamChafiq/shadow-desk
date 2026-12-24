import { FileQuestion, FlaskConical, Grid3x3 } from 'lucide-react'
import { Link, useParams } from 'react-router'

import { useGetRun } from '@/api/generated/endpoints/runs/runs'
import type { RunDetail } from '@/api/generated/model'
import { EmptyState } from '@/components/EmptyState'
import { PageHeader } from '@/components/PageHeader'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { RobustnessTab } from '@/features/robustness/RobustnessTab'
import { AssumptionsStrip } from '@/features/runs/AssumptionsStrip'
import { MetricsStrip } from '@/features/runs/MetricsStrip'
import { ConfigTab } from '@/features/runs/detail/ConfigTab'
import { LedgerTab } from '@/features/runs/detail/LedgerTab'
import { OverviewTab } from '@/features/runs/detail/OverviewTab'
import { PositionsTab } from '@/features/runs/detail/PositionsTab'
import { PriceTab } from '@/features/runs/detail/PriceTab'
import { StackTab } from '@/features/runs/detail/StackTab'
import { TradesTab } from '@/features/runs/detail/TradesTab'
import { formatDateTime, formatMoney } from '@/lib/format'

/** Run detail: every number of one backtest, with its assumptions. */
export function RunDetailPage() {
  const { runId = '' } = useParams()
  const query = useGetRun(runId)

  if (query.isLoading) {
    return (
      <div className="grid gap-4" aria-busy="true">
        <Skeleton className="h-10 w-80" />
        <Skeleton className="h-10 w-full" />
        <Skeleton className="h-20 w-full" />
        <Skeleton className="h-80 w-full" />
      </div>
    )
  }
  if (query.data?.status === 404) {
    return (
      <EmptyState icon={FileQuestion} title="Run not found">
        No stored run has the id <span className="font-mono">{runId}</span>.{' '}
        <Link to="/lab" className="underline">
          Back to the Lab
        </Link>
      </EmptyState>
    )
  }
  if (query.isError || query.data?.status !== 200) {
    return (
      <Alert variant="destructive">
        <AlertTitle>The run could not be loaded</AlertTitle>
        <AlertDescription>Is the API running? Try again in a moment.</AlertDescription>
      </Alert>
    )
  }
  return <RunDetailView run={query.data.data} />
}

function RunDetailView({ run }: { run: RunDetail }) {
  const composite = Boolean(run.config.sleeves?.length) || Boolean(run.config.overlays?.length)
  const target = run.universe ? `${run.universe.name} v${run.universe.version}` : run.symbols.join(', ')
  return (
    <div className="grid gap-4">
      <PageHeader
        title={run.config.sleeves?.length ? `stack of ${run.config.sleeves.map((s) => s.strategy).join(' + ')}` : `${run.config.strategy} on ${target}`}
        description={`Run ${run.run_id} · ${formatDateTime(run.created_at)} · ${formatMoney(run.initial_capital)} → ${formatMoney(run.final_equity)}`}
        actions={
          <div className="flex flex-wrap justify-end gap-2">
            <Button variant="outline" size="sm" asChild>
              <Link to={`/sweeps?run=${run.run_id}`}>
                <Grid3x3 className="size-4" aria-hidden /> Sweep this run
              </Link>
            </Button>
            <Button variant="outline" size="sm" asChild>
              <Link to={`/lab?from=${run.run_id}`}>
                <FlaskConical className="size-4" aria-hidden /> Clone to Lab
              </Link>
            </Button>
          </div>
        }
      />
      <AssumptionsStrip assumptions={run.assumptions} firstSession={run.first_session} lastSession={run.last_session} />
      <MetricsStrip
        metrics={run.metrics}
        benchmark={run.benchmark ? { symbol: run.benchmark.symbol, metrics: run.benchmark.metrics } : null}
        definitions={run.metric_definitions}
        trials={run.trials}
        trialNumber={run.assumptions.trial_count}
      />
      {run.data_changed && (
        <Alert>
          <AlertTitle>The data changed since this run</AlertTitle>
          <AlertDescription>Stored bars were revised or re-ingested: re-running this config would not reproduce these numbers exactly.</AlertDescription>
        </Alert>
      )}
      {(run.warnings.length > 0 || run.excluded.length > 0) && (
        <Alert>
          <AlertTitle>
            {run.warnings.length} warning(s){run.excluded.length > 0 && `, ${run.excluded.length} symbol(s) excluded`}
          </AlertTitle>
          <AlertDescription>
            <details>
              <summary className="cursor-pointer">Show</summary>
              <ul className="mt-1 list-disc pl-4 text-xs">
                {run.excluded.map((e) => (
                  <li key={e.symbol}>
                    {e.symbol} excluded: {e.reason}
                  </li>
                ))}
                {run.warnings.map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            </details>
          </AlertDescription>
        </Alert>
      )}
      <Tabs defaultValue="overview">
        <TabsList>
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="price">Price & trades</TabsTrigger>
          <TabsTrigger value="trades">Trades</TabsTrigger>
          <TabsTrigger value="positions">Positions</TabsTrigger>
          <TabsTrigger value="ledger">Ledger</TabsTrigger>
          {composite && <TabsTrigger value="stack">Stack</TabsTrigger>}
          <TabsTrigger value="robustness">Robustness</TabsTrigger>
          <TabsTrigger value="config">Config</TabsTrigger>
        </TabsList>
        {composite && (
          <TabsContent value="stack" className="mt-4">
            <StackTab run={run} />
          </TabsContent>
        )}
        <TabsContent value="overview" className="mt-4">
          <OverviewTab run={run} />
        </TabsContent>
        <TabsContent value="price" className="mt-4">
          <PriceTab run={run} />
        </TabsContent>
        <TabsContent value="trades" className="mt-4">
          <TradesTab run={run} />
        </TabsContent>
        <TabsContent value="positions" className="mt-4">
          <PositionsTab run={run} />
        </TabsContent>
        <TabsContent value="ledger" className="mt-4">
          <LedgerTab run={run} />
        </TabsContent>
        <TabsContent value="robustness" className="mt-4">
          <RobustnessTab run={run} />
        </TabsContent>
        <TabsContent value="config" className="mt-4">
          <ConfigTab run={run} />
        </TabsContent>
      </Tabs>
    </div>
  )
}
