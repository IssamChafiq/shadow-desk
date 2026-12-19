import { useState } from 'react'

import { useGetRunTrades } from '@/api/generated/endpoints/runs/runs'
import type { RunDetail } from '@/api/generated/model'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { formatMoney, formatNumber } from '@/lib/format'
import { cn } from '@/lib/utils'

const ALL = '__all__'
const PAGE = 50

/** Every fill with the reason of the decision behind it, newest first. */
export function TradesTab({ run }: { run: RunDetail }) {
  const [symbol, setSymbol] = useState(ALL)
  const [page, setPage] = useState(0)
  const trades = useGetRunTrades(run.run_id, symbol === ALL ? undefined : { symbol })
  const rows = trades.data?.status === 200 ? [...trades.data.data].reverse() : []
  const pages = Math.max(1, Math.ceil(rows.length / PAGE))
  const shown = rows.slice(page * PAGE, (page + 1) * PAGE)
  return (
    <div className="grid gap-3">
      <div className="flex items-center gap-2">
        <Label htmlFor="trades-symbol">Symbol</Label>
        <Select
          value={symbol}
          onValueChange={(v) => {
            setSymbol(v)
            setPage(0)
          }}
        >
          <SelectTrigger id="trades-symbol" className="w-40">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>All symbols</SelectItem>
            {run.symbols.map((s) => (
              <SelectItem key={s} value={s}>
                {s}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <span className="ml-auto text-xs text-muted-foreground">{rows.length} fill(s)</span>
      </div>
      <div className="overflow-x-auto rounded-md border">
        <Table aria-label="Trades">
          <TableHeader>
            <TableRow>
              <TableHead>Filled</TableHead>
              <TableHead>Decided</TableHead>
              <TableHead>Symbol</TableHead>
              <TableHead>Side</TableHead>
              <TableHead className="text-right">Quantity</TableHead>
              <TableHead className="text-right">Fill price</TableHead>
              <TableHead className="text-right">Commission</TableHead>
              <TableHead className="text-right">Slippage</TableHead>
              <TableHead>Reason</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {trades.isLoading && (
              <TableRow>
                <TableCell colSpan={9}>
                  <Skeleton className="h-4 w-full" />
                </TableCell>
              </TableRow>
            )}
            {!trades.isLoading && rows.length === 0 && (
              <TableRow>
                <TableCell colSpan={9} className="py-6 text-center text-sm text-muted-foreground">
                  No trade.
                </TableCell>
              </TableRow>
            )}
            {shown.map((t, i) => (
              <TableRow key={`${t.session}-${t.symbol}-${i}`}>
                <TableCell className="font-mono text-xs">{t.session}</TableCell>
                <TableCell className="font-mono text-xs text-muted-foreground">{t.decided_on}</TableCell>
                <TableCell>{t.symbol}</TableCell>
                <TableCell className={cn('font-medium', t.side === 'buy' ? 'text-pnl-up' : 'text-pnl-down')}>{t.side}</TableCell>
                <TableCell className="text-right font-mono tabular-nums">{formatNumber(t.quantity, 4)}</TableCell>
                <TableCell className="text-right font-mono tabular-nums" title={`Reference ${formatMoney(t.reference_price)}`}>
                  {formatMoney(t.fill_price)}
                </TableCell>
                <TableCell className="text-right font-mono tabular-nums">{formatMoney(t.commission)}</TableCell>
                <TableCell className="text-right font-mono tabular-nums">{formatMoney(t.slippage_cost)}</TableCell>
                <TableCell className="max-w-md text-xs whitespace-normal">{t.reason}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      {pages > 1 && (
        <div className="flex items-center justify-end gap-2 text-xs">
          <Button variant="outline" size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>
            Newer
          </Button>
          <span className="text-muted-foreground">
            Page {page + 1} of {pages}
          </span>
          <Button variant="outline" size="sm" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>
            Older
          </Button>
        </div>
      )}
    </div>
  )
}
