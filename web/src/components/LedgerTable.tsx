import type { JournalEntryOut } from '@/api/generated/model'
import { Button } from '@/components/ui/button'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { formatMoney } from '@/lib/format'

interface LedgerTableProps {
  entries: JournalEntryOut[] | undefined
  /** Zero-based. */
  page: number
  pages: number
  onPage: (page: number) => void
}

/** One page of double-entry lines, with its pager. Paging counts entries, not lines. */
export function LedgerTable({ entries, page, pages, onPage }: LedgerTableProps) {
  return (
    <>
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
            {entries?.flatMap((e) =>
              e.postings.map((p, i) => (
                <TableRow key={`${e.session}-${e.entry_id}-${i}`} className={i === 0 ? 'border-t-2' : undefined}>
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
        <Button variant="outline" size="sm" disabled={page === 0} onClick={() => onPage(page - 1)}>
          Previous
        </Button>
        <span className="text-muted-foreground">
          Page {page + 1} of {pages}
        </span>
        <Button variant="outline" size="sm" disabled={page + 1 >= pages} onClick={() => onPage(page + 1)}>
          Next
        </Button>
      </div>
    </>
  )
}
