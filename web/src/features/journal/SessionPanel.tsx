import { FileQuestion, TriangleAlert } from 'lucide-react'
import type { ReactNode } from 'react'

import { useGetSession } from '@/api/generated/endpoints/sessions/sessions'
import type { JournalEntryView } from '@/api/generated/model'
import { EmptyState } from '@/components/EmptyState'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { fillRows, orderRows, type Row } from '@/features/today/rows'
import { formatDateTime, formatInteger, formatMoney, formatNumber, formatPercent } from '@/lib/format'

function Block({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="space-y-1">
      <h3 className="font-medium">{title}</h3>
      {children}
    </section>
  )
}

function RowList({ rows, empty }: { rows: Row[]; empty: string }) {
  if (rows.length === 0) return <p className="text-muted-foreground">{empty}</p>
  return (
    <ul className="divide-y rounded-lg border">
      {rows.map((row, index) => (
        <li key={index} className="px-3 py-2">
          <p className="num">{row.head}</p>
          <p className="text-muted-foreground">{row.text}</p>
        </li>
      ))}
    </ul>
  )
}

/** A table of one row per symbol: the symbol, then right-aligned figures. */
function SymbolTable({ columns, rows }: { columns: string[]; rows: [string, ...string[]][] }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Symbol</TableHead>
          {columns.map((column) => (
            <TableHead key={column} className="text-right">
              {column}
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map(([symbol, ...values]) => (
          <TableRow key={symbol}>
            <TableCell className="font-medium">{symbol}</TableCell>
            {values.map((value, index) => (
              <TableCell key={columns[index]} className="num text-right">
                {value}
              </TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

function Entry({ entry }: { entry: JournalEntryView }) {
  const { equity, positions } = entry
  const bars = Object.entries(entry.bars).sort(([a], [b]) => a.localeCompare(b))
  return (
    <>
      <p className="num text-muted-foreground">
        Revision {entry.revision} · {entry.backfilled ? 'backfilled (computed after the fact)' : 'live'} · recorded {formatDateTime(entry.created_at)}
      </p>
      <Block title="Equity at the close">
        <p className="num">
          Equity {formatMoney(equity.equity)} · cash {formatMoney(equity.cash)} · gross exposure {formatPercent(equity.gross_exposure)} · net exposure{' '}
          {formatPercent(equity.net_exposure)}
        </p>
      </Block>
      <Block title="Fills">
        <RowList rows={fillRows(entry)} empty="No orders filled in this session." />
      </Block>
      <Block title="Orders queued for the next open">
        <RowList rows={orderRows(entry)} empty="No orders were queued at this close." />
      </Block>
      <Block title="Positions">
        {positions.length === 0 ? (
          <p className="text-muted-foreground">No open positions at this close.</p>
        ) : (
          <SymbolTable
            columns={['Quantity', 'Mark price', 'Value', 'Weight']}
            rows={positions.map((p) => [p.symbol, formatNumber(p.quantity, 4), formatMoney(p.price), formatMoney(p.value), formatPercent(p.weight)])}
          />
        )}
      </Block>
      <Block title="Bar values used">
        {bars.length === 0 ? (
          <p className="text-muted-foreground">No bar values were recorded.</p>
        ) : (
          <SymbolTable
            columns={['Open', 'High', 'Low', 'Close', 'Volume']}
            rows={bars.map(([symbol, bar]) => [
              symbol,
              formatNumber(bar.open, 4),
              formatNumber(bar.high, 4),
              formatNumber(bar.low, 4),
              formatNumber(bar.close, 4),
              formatInteger(bar.volume),
            ])}
          />
        )}
      </Block>
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 text-muted-foreground">
        <dt>Code version</dt>
        <dd className="font-mono break-all">{entry.code_version}</dd>
        <dt>Snapshot hash</dt>
        <dd className="font-mono break-all">{entry.snapshot_hash}</dd>
      </dl>
    </>
  )
}

/** What the journal holds for one account on one session: its current (highest) revision. */
export function SessionPanel({ accountId, date }: { accountId: string; date: string }) {
  const query = useGetSession(date)
  const data = query.data?.status === 200 ? query.data.data : undefined
  const entry = data?.accounts.find((a) => a.account_id === accountId)?.entry

  let body: ReactNode
  if (query.isError || (query.data && !data))
    body = (
      <EmptyState icon={TriangleAlert} title="The session could not be loaded">
        Is the API running? Start it with <code>just dev</code>, then reload this page.
      </EmptyState>
    )
  else if (!data) body = <Skeleton className="h-60 w-full" />
  else if (!entry)
    body = (
      <EmptyState icon={FileQuestion} title="No entry for this session">
        The journal holds nothing for this account on {date}.
      </EmptyState>
    )
  else body = <Entry entry={entry} />

  return (
    <section aria-label={`Session ${date}`} className="space-y-3 rounded-lg border p-4 text-sm">
      <h2 className="num text-base font-semibold">Session {date}</h2>
      {body}
    </section>
  )
}
