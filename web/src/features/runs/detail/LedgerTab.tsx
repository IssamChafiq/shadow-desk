import { useState } from 'react'

import { useGetRunLedger } from '@/api/generated/endpoints/runs/runs'
import type { RunDetail } from '@/api/generated/model'
import { Button } from '@/components/ui/button'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { formatMoney } from '@/lib/format'

const PAGE = 50

/** Double-entry journal: every entry balances, debits equal credits. */
export function LedgerTab({ run }: { run: RunDetail }) {
  const [page, setPage] = useState(0)
  const ledger = useGetRunLedger(run.run_id, { limit: PAGE, offset: page * PAGE })
  const data = ledger.data?.status === 200 ? ledger.data.data : null
  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE)) : 1
  return (
    <div className="grid gap-3">
      <p className="text-xs text-muted-foreground">
        {run.ledger_entries} journal entries. Each one balances: total debits equal total credits, like a book-keeping journal.
      </p>
      <div className="overflow-x-auto rounded-md border">
        <Table aria-label="Ledger">
          <TableHeader>
            <TableRow>
              <TableHead>#</TableHead>
              <TableHead>Session</TableHead>
              <TableHead>Memo</TableHead>
              <TableHead>Account</TableHead>
              <TableHead className="text-right">Debit</TableHead>
              <TableHead className="text-right">Credit</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {data?.entries.flatMap((e) =>
              e.postings.map((p, i) => (
                <TableRow key={`${e.entry_id}-${i}`} className={i === 0 ? 'border-t-2' : undefined}>
                  <TableCell className="font-mono text-xs">{i === 0 ? e.entry_id : ''}</TableCell>
                  <TableCell className="font-mono text-xs">{i === 0 ? e.session : ''}</TableCell>
                  <TableCell className="text-xs">{i === 0 ? e.memo : ''}</TableCell>
                  <TableCell className="font-mono text-xs">{p.account}</TableCell>
                  <TableCell className="text-right font-mono tabular-nums">{p.debit ? formatMoney(p.debit) : ''}</TableCell>
                  <TableCell className="text-right font-mono tabular-nums">{p.credit ? formatMoney(p.credit) : ''}</TableCell>
                </TableRow>
              )),
            )}
          </TableBody>
        </Table>
      </div>
      <div className="flex items-center justify-end gap-2 text-xs">
        <Button variant="outline" size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>
          Previous
        </Button>
        <span className="text-muted-foreground">
          Page {page + 1} of {pages}
        </span>
        <Button variant="outline" size="sm" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>
          Next
        </Button>
      </div>
    </div>
  )
}
