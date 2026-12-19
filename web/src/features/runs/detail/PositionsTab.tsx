import { useState } from 'react'

import { useGetRunPositions } from '@/api/generated/endpoints/runs/runs'
import type { RunDetail } from '@/api/generated/model'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { formatMoney, formatNumber, formatPercent } from '@/lib/format'

/** Holdings at the close of a chosen session (the latest session on or before the date). */
export function PositionsTab({ run }: { run: RunDetail }) {
  const [on, setOn] = useState(run.last_session)
  const positions = useGetRunPositions(run.run_id, { on })
  const data = positions.data?.status === 200 ? positions.data.data : null
  return (
    <div className="grid gap-3">
      <div className="flex items-center gap-2">
        <Label htmlFor="positions-on">Holdings at the close of</Label>
        <Input id="positions-on" type="date" className="w-44" min={run.first_session} max={run.last_session} value={on} onChange={(e) => e.target.value && setOn(e.target.value)} />
        {data && data.session !== on && <span className="text-xs text-muted-foreground">Session shown: {data.session}</span>}
      </div>
      <div className="overflow-x-auto rounded-md border">
        <Table aria-label="Positions">
          <TableHeader>
            <TableRow>
              <TableHead>Symbol</TableHead>
              <TableHead className="text-right">Quantity</TableHead>
              <TableHead className="text-right">Price</TableHead>
              <TableHead className="text-right">Value</TableHead>
              <TableHead className="text-right">Weight</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {data?.positions.length === 0 && (
              <TableRow>
                <TableCell colSpan={5} className="py-6 text-center text-sm text-muted-foreground">
                  All in cash on this session.
                </TableCell>
              </TableRow>
            )}
            {data?.positions.map((p) => (
              <TableRow key={p.symbol}>
                <TableCell>{p.symbol}</TableCell>
                <TableCell className="text-right font-mono tabular-nums">{formatNumber(p.quantity, 4)}</TableCell>
                <TableCell className="text-right font-mono tabular-nums">{formatMoney(p.price)}</TableCell>
                <TableCell className="text-right font-mono tabular-nums">{formatMoney(p.value)}</TableCell>
                <TableCell className="text-right font-mono tabular-nums">{formatPercent(p.weight)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </div>
  )
}
