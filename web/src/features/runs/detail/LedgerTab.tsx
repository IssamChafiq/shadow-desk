import { useState } from 'react'

import { useGetRunLedger } from '@/api/generated/endpoints/runs/runs'
import type { RunDetail } from '@/api/generated/model'
import { LedgerTable } from '@/components/LedgerTable'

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
      <LedgerTable entries={data?.entries} page={page} pages={pages} onPage={setPage} />
    </div>
  )
}
