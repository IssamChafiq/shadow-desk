import { Database, Plus, RefreshCw, TriangleAlert } from 'lucide-react'
import { useState } from 'react'

import { useListDataSymbols, useRefreshData } from '@/api/generated/endpoints/data/data'
import { useListUniverses } from '@/api/generated/endpoints/universes/universes'
import type { RefreshRequest, SymbolCoverageOut, UniverseOut } from '@/api/generated/model'
import { EmptyState } from '@/components/EmptyState'
import { PageHeader } from '@/components/PageHeader'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { JobPanel } from '@/features/data/JobPanel'
import { QualityBadge } from '@/features/data/QualityBadge'
import { QualitySheet } from '@/features/data/QualitySheet'
import { UniverseEditor } from '@/features/data/UniverseEditor'
import { useActiveJob } from '@/features/data/useActiveJob'
import { formatDateTime, formatInteger, formatSession, formatYears } from '@/lib/format'

const DEFAULT_UNIVERSE = 'core_etf_us'

function CoverageSummary({ items }: { items: SymbolCoverageOut[] }) {
  const ingested = items.filter((i) => i.provider)
  const count = (status: string) => ingested.filter((i) => i.quality === status).length
  const stats = [
    { label: 'Symbols', value: items.length },
    { label: 'Ingested', value: ingested.length },
    { label: 'Up to date', value: ingested.filter((i) => i.up_to_date).length },
    { label: 'Quality OK', value: count('ok') },
    { label: 'Warnings', value: count('warn') },
    { label: 'Errors', value: count('error') },
  ]
  return (
    <dl className="grid grid-cols-3 gap-3 sm:grid-cols-6">
      {stats.map((s) => (
        <div key={s.label} className="rounded-lg border px-3 py-2">
          <dt className="text-xs text-muted-foreground">{s.label}</dt>
          <dd className="num text-lg font-medium">{s.value}</dd>
        </div>
      ))}
    </dl>
  )
}

interface CoverageTableProps {
  items: SymbolCoverageOut[]
  busy: boolean
  onInspect: (symbol: string) => void
  onRefresh: (symbol: string) => void
}

function CoverageTable({ items, busy, onInspect, onRefresh }: CoverageTableProps) {
  return (
    <div className="rounded-lg border">
      <Table aria-label="Symbol coverage">
        <TableHeader>
          <TableRow>
            <TableHead>Symbol</TableHead>
            <TableHead>Quality</TableHead>
            <TableHead>Provider</TableHead>
            <TableHead>First session</TableHead>
            <TableHead>Last session</TableHead>
            <TableHead className="text-right">History</TableHead>
            <TableHead className="text-right">Bars</TableHead>
            <TableHead>Last ingested</TableHead>
            <TableHead className="sr-only">Actions</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {items.map((item) => (
            <TableRow key={item.symbol}>
              <TableCell className="font-medium">
                <button
                  type="button"
                  className="underline-offset-4 hover:underline disabled:no-underline"
                  disabled={!item.provider}
                  onClick={() => onInspect(item.symbol)}
                >
                  {item.symbol}
                </button>
              </TableCell>
              <TableCell>
                <QualityBadge status={item.quality} />
              </TableCell>
              <TableCell className="text-muted-foreground">{item.provider ?? '—'}</TableCell>
              <TableCell className="num">{formatSession(item.first_date)}</TableCell>
              <TableCell className="num">
                {formatSession(item.last_date)}
                {item.provider && !item.up_to_date && (
                  <span className="ml-2 text-xs text-amber-600 dark:text-amber-400">stale</span>
                )}
              </TableCell>
              <TableCell className="num text-right">{formatYears(item.years)}</TableCell>
              <TableCell className="num text-right">{formatInteger(item.bars || null)}</TableCell>
              <TableCell className="text-xs text-muted-foreground">{formatDateTime(item.last_ingested_at)}</TableCell>
              <TableCell className="text-right">
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label={`Refresh ${item.symbol}`}
                  disabled={busy}
                  onClick={() => onRefresh(item.symbol)}
                >
                  <RefreshCw className="size-4" />
                </Button>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}

export function DataPage() {
  const [universeName, setUniverseName] = useState(DEFAULT_UNIVERSE)
  const [inspected, setInspected] = useState<string | null>(null)
  const [editor, setEditor] = useState<{ open: boolean; base?: UniverseOut }>({ open: false })
  const [confirmFull, setConfirmFull] = useState(false)
  const [jobId, setJobId] = useActiveJob()
  const [refreshError, setRefreshError] = useState<string | null>(null)

  const universesQuery = useListUniverses()
  const universes = universesQuery.data?.status === 200 ? universesQuery.data.data : []
  const universe = universes.find((u) => u.name === universeName)
  const coverageQuery = useListDataSymbols({ universe: universeName })
  const coverage = coverageQuery.data?.status === 200 ? coverageQuery.data.data : undefined
  const refresh = useRefreshData()
  const apiDown = universesQuery.isError || coverageQuery.isError

  const start = async (request: RefreshRequest) => {
    setRefreshError(null)
    const response = await refresh.mutateAsync({ data: request })
    if (response.status === 202) setJobId(response.data.job_id)
    else setRefreshError(response.data.detail ?? response.data.title)
  }

  const busy = refresh.isPending
  return (
    <>
      <PageHeader
        title="Data"
        description="Market data coverage, quality checks and universes."
        actions={
          <div className="flex gap-2">
            <Button variant="outline" onClick={() => setEditor({ open: true })}>
              <Plus className="size-4" /> New universe
            </Button>
            <Button disabled={!universe || busy} onClick={() => void start({ universe: universeName })}>
              <RefreshCw className="size-4" /> Refresh universe
            </Button>
          </div>
        }
      />

      {apiDown ? (
        <EmptyState icon={Database} title="The API is not reachable">
          Start it with <code>just dev</code>, then reload this page.
        </EmptyState>
      ) : (
        <div className="space-y-6">
          <section className="flex flex-wrap items-end justify-between gap-4">
            <div className="space-y-1.5">
              <label htmlFor="universe-picker" className="text-xs text-muted-foreground">
                Universe
              </label>
              <Select value={universeName} onValueChange={setUniverseName}>
                <SelectTrigger id="universe-picker" className="w-72">
                  <SelectValue placeholder="Choose a universe" />
                </SelectTrigger>
                <SelectContent>
                  {universes.map((u) => (
                    <SelectItem key={u.name} value={u.name}>
                      {u.name} · v{u.version} · {u.symbols.length} symbols
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="flex gap-2">
              <Button variant="outline" size="sm" disabled={!universe} onClick={() => setEditor({ open: true, base: universe })}>
                Edit as new version
              </Button>
              <Button variant="outline" size="sm" disabled={!universe || busy} onClick={() => setConfirmFull(true)}>
                Full re-ingest
              </Button>
            </div>
          </section>

          {universe && (
            <p className="text-sm text-muted-foreground">
              {universe.description}
              {universe.source === 'user' && ' (created in the app)'}
            </p>
          )}
          {universe?.survivorship_warning && (
            <Alert>
              <TriangleAlert className="size-4" />
              <AlertTitle>Survivorship bias</AlertTitle>
              <AlertDescription>
                {universe.survivorship_warning} Selected on {universe.selection_date ?? 'an unknown date'}.
              </AlertDescription>
            </Alert>
          )}
          {refreshError && (
            <Alert variant="destructive">
              <AlertTitle>Refresh refused</AlertTitle>
              <AlertDescription>{refreshError}</AlertDescription>
            </Alert>
          )}

          {jobId && <JobPanel jobId={jobId} onDismiss={() => setJobId(null)} />}

          {coverage ? (
            <>
              <CoverageSummary items={coverage.items} />
              <CoverageTable
                items={coverage.items}
                busy={busy}
                onInspect={setInspected}
                onRefresh={(symbol) => void start({ symbols: [symbol] })}
              />
              <p className="text-xs text-muted-foreground">
                Raw daily bars as traded (split-reversed from the provider), stored per provider in Parquet. The adjusted
                price basis is computed on read. Latest session in store: {formatSession(coverage.latest_session)}.
              </p>
            </>
          ) : (
            <Skeleton className="h-64 w-full" />
          )}
        </div>
      )}

      <QualitySheet symbol={inspected} onOpenChange={(open) => !open && setInspected(null)} />
      {editor.open && (
        <UniverseEditor
          key={editor.base ? `${editor.base.name}-${editor.base.version}` : 'new'}
          open
          base={editor.base}
          onOpenChange={(open) => !open && setEditor({ open: false })}
          onCreated={(u) => setUniverseName(u.name)}
        />
      )}
      <Dialog open={confirmFull} onOpenChange={setConfirmFull}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Full re-ingest of {universeName}?</DialogTitle>
            <DialogDescription>
              Downloads the whole history of every symbol again and replaces the stored bars. Unchanged bars keep their
              original ingestion time; any revised value changes the content hash of the series.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmFull(false)}>
              Cancel
            </Button>
            <Button
              onClick={() => {
                setConfirmFull(false)
                void start({ universe: universeName, full: true })
              }}
            >
              Re-ingest everything
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}
