import { useQuery } from '@tanstack/react-query'
import { GitCompareArrows, X } from 'lucide-react'
import { useMemo } from 'react'
import { Link, useSearchParams } from 'react-router'

import { compareRuns } from '@/api/generated/endpoints/runs/runs'
import type { CompareResult } from '@/api/generated/model'
import { EmptyState } from '@/components/EmptyState'
import { PageHeader } from '@/components/PageHeader'
import { EChart } from '@/components/charts/EChart'
import { useChartTheme } from '@/components/charts/chartTheme'
import { correlationOption, overlayOption } from '@/components/charts/options'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { useEngineLabel } from '@/features/engines/useEngineLabel'
import { ChartCard } from '@/features/runs/detail/ChartCard'
import { RunsTable } from '@/features/runs/RunsTable'
import { bestIndexes, DSR_DEFINITION, formatMetric, metricLabel } from '@/features/runs/metricFormat'
import { TrialNote } from '@/features/validation/TrialNote'
import { cn } from '@/lib/utils'

const MAX_RUNS = 6

function directionHint(key: string, direction: string): string {
  // Drawdowns are negative fractions: "higher" means closer to zero.
  if (key === 'max_drawdown') return 'closer to 0 is better'
  return direction === 'higher' ? 'higher is better' : 'lower is better'
}

/** Compare: 2–6 runs side by side on their common sessions. */
export function ComparePage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const selected = useMemo(() => (searchParams.get('runs') ?? '').split(',').filter(Boolean).slice(0, MAX_RUNS), [searchParams])
  const setSelected = (ids: string[]) => setSearchParams(ids.length ? { runs: ids.join(',') } : {}, { replace: true })
  const toggle = (id: string) => setSelected(selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id])

  const query = useQuery({
    queryKey: ['/api/v1/runs/compare', selected],
    queryFn: ({ signal }) => compareRuns({ run_ids: selected }, { signal }),
    enabled: selected.length >= 2,
  })
  const result = query.data?.status === 200 ? query.data.data : null
  const problem = query.data && query.data.status !== 200 ? query.data.data : null

  return (
    <>
      <PageHeader title="Compare" description="Pick 2 to 6 runs: curves rebased on their common sessions, metrics side by side, correlations." />
      <div className="grid gap-4">
        <section aria-label="Selected runs" className="flex flex-wrap items-center gap-2">
          <span className="text-sm text-muted-foreground">
            Selected {selected.length} / {MAX_RUNS}
          </span>
          {selected.map((id) => (
            <Badge key={id} variant="secondary" className="gap-1 font-mono">
              {id}
              <button type="button" aria-label={`Remove ${id}`} onClick={() => toggle(id)}>
                <X className="size-3" />
              </button>
            </Badge>
          ))}
          {selected.length > 0 && (
            <Button variant="ghost" size="sm" onClick={() => setSelected([])}>
              Clear
            </Button>
          )}
        </section>

        {selected.length < 2 && (
          <EmptyState icon={GitCompareArrows} title="Select at least two runs">
            Tick runs in the table below, or in the Lab's recent runs.
          </EmptyState>
        )}
        {query.isLoading && <Skeleton className="h-80 w-full" />}
        {(query.isError || problem) && (
          <Alert variant="destructive">
            <AlertTitle>These runs cannot be compared</AlertTitle>
            <AlertDescription>
              {problem?.errors?.[0]?.msg ?? problem?.detail ?? problem?.title ?? 'The API could not be reached.'}
            </AlertDescription>
          </Alert>
        )}
        {result && selected.length >= 2 && <CompareView result={result} />}

        <section aria-label="All runs" className="grid gap-2">
          <h2 className="text-sm font-medium">All runs</h2>
          <RunsTable controls pageSize={15} label="All runs" selected={selected} onToggle={toggle} maxSelected={MAX_RUNS} />
        </section>
      </div>
    </>
  )
}

function CompareView({ result }: { result: CompareResult }) {
  const theme = useChartTheme()
  const engineLabel = useEngineLabel()
  const labels = useMemo(() => result.runs.map((r) => r.label), [result])
  const equity = useMemo(() => overlayOption(theme, result.sessions, labels, result.equity, 'growth'), [theme, result, labels])
  const drawdown = useMemo(() => overlayOption(theme, result.sessions, labels, result.drawdown, 'drawdown'), [theme, result, labels])
  const correlation = useMemo(() => correlationOption(theme, labels, result.correlation), [theme, result, labels])
  const first = result.sessions[0]
  const last = result.sessions[result.sessions.length - 1]
  // The API's metrics are those stored with each run; the DSR is as of now, so its row is added here.
  const rows = result.metrics.flatMap((row) =>
    row.key === 'sharpe' ? [row, { key: 'dsr', direction: 'higher', values: result.runs.map((r) => r.trials.dsr) }] : [row],
  )

  return (
    <div className="grid gap-4">
      {result.differences.length > 0 && (
        <Alert>
          <AlertTitle>These runs do not share every assumption</AlertTitle>
          <AlertDescription>
            <ul className="list-disc pl-4 text-xs">
              {result.differences.map((d) => (
                <li key={d}>{d}</li>
              ))}
            </ul>
          </AlertDescription>
        </Alert>
      )}
      <ChartCard title="Growth of 1 on the common sessions" description={`${first} → ${last} · ${result.sessions.length} sessions every run covers`}>
        <EChart option={equity} label="Rebased equity curves" className="h-80" />
      </ChartCard>
      <div className="grid gap-4 xl:grid-cols-2">
        <ChartCard title="Drawdowns" description="From each rebased curve's own peaks.">
          <EChart option={drawdown} label="Drawdown overlay" />
        </ChartCard>
        <ChartCard title="Correlation of daily returns" description="Over the common sessions only. Low correlation = diversification.">
          <EChart option={correlation} label="Correlation matrix" height={Math.max(220, labels.length * 48 + 100)} />
        </ChartCard>
      </div>
      <div className="overflow-x-auto rounded-md border">
        <Table aria-label="Metrics comparison">
          <TableHeader>
            <TableRow>
              <TableHead>Metric (whole run)</TableHead>
              {result.runs.map((r) => (
                <TableHead key={r.run_id} className="text-right">
                  <Link to={`/runs/${r.run_id}`} className="hover:underline">
                    {r.label}
                  </Link>
                  <div className="text-[11px] font-normal text-muted-foreground">{engineLabel(String(r.assumptions.engine))} engine</div>
                  <div className="text-[11px] font-normal text-muted-foreground">
                    {r.first_session} → {r.last_session}
                  </div>
                </TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((row) => {
              const best = new Set(bestIndexes(row.values, row.direction))
              return (
                <TableRow key={row.key}>
                  <TableCell className="text-sm">
                    {row.key === 'dsr' ? (
                      <Tooltip>
                        <TooltipTrigger asChild>
                          <span tabIndex={0} className="cursor-help underline decoration-dotted underline-offset-2">
                            {metricLabel(row.key)}
                          </span>
                        </TooltipTrigger>
                        <TooltipContent className="max-w-xs">{DSR_DEFINITION}</TooltipContent>
                      </Tooltip>
                    ) : (
                      metricLabel(row.key)
                    )}
                    {row.direction !== 'neutral' && (
                      <span className="ml-1 text-[11px] text-muted-foreground">({directionHint(row.key, row.direction)})</span>
                    )}
                  </TableCell>
                  {row.values.map((v, i) => (
                    <TableCell
                      key={result.runs[i]!.run_id}
                      data-best={best.has(i) ? 'true' : undefined}
                      className={cn('text-right font-mono tabular-nums', best.has(i) && 'bg-pnl-up/15 font-semibold')}
                    >
                      {formatMetric(row.key, v)}
                      {row.key === 'sharpe' && (
                        <div>
                          <TrialNote trials={result.runs[i]!.trials} trialNumber={Number(result.runs[i]!.assumptions.trial_count)} />
                        </div>
                      )}
                    </TableCell>
                  ))}
                </TableRow>
              )
            })}
          </TableBody>
        </Table>
      </div>
    </div>
  )
}
