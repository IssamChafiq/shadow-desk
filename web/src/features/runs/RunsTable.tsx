import { useState } from 'react'
import { Link } from 'react-router'

import { useListRuns } from '@/api/generated/endpoints/runs/runs'
import { useListStrategies } from '@/api/generated/endpoints/strategies/strategies'
import type { RunSort, RunSummary } from '@/api/generated/model'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useEngineLabel } from '@/features/engines/useEngineLabel'
import { formatDateTime, formatPercent, formatRatio, formatSignedPercent } from '@/lib/format'
import { cn } from '@/lib/utils'

interface RunsTableProps {
  /** Rows per page. */
  pageSize?: number
  /** Show strategy filter, sort and paging controls. */
  controls?: boolean
  selected?: string[]
  onToggle?: (runId: string) => void
  /** Most runs that can be selected (Compare takes 6). */
  maxSelected?: number
  label?: string
}

const ALL = '__all__'

/** Stored runs with their headline numbers and assumptions; optionally selectable for Compare. */
export function RunsTable({ pageSize = 10, controls = false, selected, onToggle, maxSelected = 6, label = 'Runs' }: RunsTableProps) {
  const [page, setPage] = useState(0)
  const [sort, setSort] = useState<RunSort>('created_at')
  const [strategy, setStrategy] = useState<string>(ALL)
  const { data, isLoading, isError } = useListRuns({
    limit: pageSize,
    offset: page * pageSize,
    sort,
    strategy: strategy === ALL ? undefined : strategy,
  })
  const { data: strategiesData } = useListStrategies({ query: { enabled: controls } })
  const strategies = strategiesData?.status === 200 ? strategiesData.data : []
  const runs: RunSummary[] = data?.status === 200 ? data.data.items : []
  const total = data?.status === 200 ? data.data.total : 0
  const selectable = selected !== undefined && onToggle !== undefined
  const engineLabel = useEngineLabel({ enabled: runs.some((r) => r.engine !== 'reference') })

  return (
    <div className="grid gap-3">
      {controls && (
        <div className="flex flex-wrap items-center gap-2">
          <Select
            value={strategy}
            onValueChange={(v) => {
              setStrategy(v)
              setPage(0)
            }}
          >
            <SelectTrigger className="w-48" aria-label="Filter by strategy">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>All strategies</SelectItem>
              {strategies.map((s) => (
                <SelectItem key={s.id} value={s.id}>
                  {s.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select
            value={sort}
            onValueChange={(v) => {
              setSort(v as RunSort)
              setPage(0)
            }}
          >
            <SelectTrigger className="w-44" aria-label="Sort runs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="created_at">Newest first</SelectItem>
              <SelectItem value="sharpe">Best Sharpe first</SelectItem>
            </SelectContent>
          </Select>
          <span className="ml-auto text-xs text-muted-foreground">{total} run(s)</span>
        </div>
      )}
      <div className="overflow-x-auto rounded-md border">
        <Table aria-label={label}>
          <TableHeader>
            <TableRow>
              {selectable && <TableHead className="w-8" />}
              <TableHead>Run</TableHead>
              <TableHead>Strategy</TableHead>
              <TableHead>Universe</TableHead>
              <TableHead>Period</TableHead>
              <TableHead>Basis</TableHead>
              <TableHead className="text-right">CAGR</TableHead>
              <TableHead className="text-right">Sharpe</TableHead>
              <TableHead className="text-right">Max DD</TableHead>
              <TableHead className="text-right">Trial</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {isLoading &&
              Array.from({ length: 3 }, (_, i) => (
                <TableRow key={i}>
                  <TableCell colSpan={selectable ? 10 : 9}>
                    <Skeleton className="h-4 w-full" />
                  </TableCell>
                </TableRow>
              ))}
            {isError && (
              <TableRow>
                <TableCell colSpan={selectable ? 10 : 9} className="text-sm text-destructive">
                  Runs could not be loaded. Is the API running?
                </TableCell>
              </TableRow>
            )}
            {!isLoading && !isError && runs.length === 0 && (
              <TableRow>
                <TableCell colSpan={selectable ? 10 : 9} className="py-6 text-center text-sm text-muted-foreground">
                  No runs yet. Build one in the Lab.
                </TableCell>
              </TableRow>
            )}
            {runs.map((run) => {
              const isSelected = selected?.includes(run.run_id) ?? false
              const full = !isSelected && (selected?.length ?? 0) >= maxSelected
              return (
                <TableRow key={run.run_id} data-state={isSelected ? 'selected' : undefined}>
                  {selectable && (
                    <TableCell>
                      <input
                        type="checkbox"
                        className="size-4 accent-primary"
                        aria-label={`Select run ${run.run_id}`}
                        checked={isSelected}
                        disabled={full}
                        onChange={() => onToggle(run.run_id)}
                      />
                    </TableCell>
                  )}
                  <TableCell>
                    <Link to={`/runs/${run.run_id}`} className="font-mono text-xs underline-offset-2 hover:underline">
                      {run.run_id}
                    </Link>
                    <div className="text-[11px] text-muted-foreground">{formatDateTime(run.created_at)}</div>
                  </TableCell>
                  <TableCell>
                    {run.strategy}
                    {run.engine !== 'reference' && <div className="text-[11px] text-muted-foreground">{engineLabel(run.engine)}</div>}
                  </TableCell>
                  <TableCell className="text-xs">{run.universe ?? `${run.symbols} symbol(s)`}</TableCell>
                  <TableCell className="font-mono text-xs whitespace-nowrap">
                    {run.first_session} → {run.last_session}
                  </TableCell>
                  <TableCell className="text-xs">
                    {run.price_basis === 'adjusted' ? 'adjusted' : 'raw'}
                    {run.frictionless && (
                      <Badge variant="destructive" className="ml-1">
                        frictionless
                      </Badge>
                    )}
                  </TableCell>
                  <TableCell className={cn('text-right font-mono tabular-nums', (run.cagr ?? 0) < 0 && 'text-pnl-down')}>
                    {formatSignedPercent(run.cagr)}
                  </TableCell>
                  <TableCell className="text-right font-mono tabular-nums">{formatRatio(run.sharpe)}</TableCell>
                  <TableCell className="text-right font-mono tabular-nums">{formatPercent(run.max_drawdown, 1)}</TableCell>
                  <TableCell className="text-right font-mono tabular-nums" title={run.research_family}>
                    #{run.trial_count}
                  </TableCell>
                </TableRow>
              )
            })}
          </TableBody>
        </Table>
      </div>
      {controls && total > pageSize && (
        <div className="flex items-center justify-end gap-2 text-xs">
          <Button variant="outline" size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>
            Previous
          </Button>
          <span className="text-muted-foreground">
            Page {page + 1} of {Math.ceil(total / pageSize)}
          </span>
          <Button variant="outline" size="sm" disabled={(page + 1) * pageSize >= total} onClick={() => setPage(page + 1)}>
            Next
          </Button>
        </div>
      )}
    </div>
  )
}
