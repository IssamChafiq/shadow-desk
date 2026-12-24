import { keepPreviousData } from '@tanstack/react-query'
import { BookOpen, TriangleAlert } from 'lucide-react'
import { useState } from 'react'

import { useGetPaperEquity, useGetPaperLedger } from '@/api/generated/endpoints/paper/paper'
import type { PaperAccountOut } from '@/api/generated/model'
import { EmptyState } from '@/components/EmptyState'
import { LedgerTable } from '@/components/LedgerTable'
import { Skeleton } from '@/components/ui/skeleton'
import { AssumptionsStrip } from '@/features/runs/AssumptionsStrip'
import { formatInteger, formatSession } from '@/lib/format'

const PAGE = 50

/**
 * The account's double-entry journal across all sessions.
 * Mount with `key={account.id}` so that paging restarts with the account.
 */
export function JournalLedger({ account }: { account: PaperAccountOut }) {
  const [page, setPage] = useState(0)
  const ledger = useGetPaperLedger(account.id, { limit: PAGE, offset: page * PAGE }, { query: { placeholderData: keepPreviousData } })
  // The equity series carries the assumptions the amounts were produced under.
  const equity = useGetPaperEquity(account.id)
  const data = ledger.data?.status === 200 ? ledger.data.data : undefined
  const series = equity.data?.status === 200 ? equity.data.data : undefined

  if (ledger.isError || equity.isError || (ledger.data && !data) || (equity.data && !series)) {
    return (
      <EmptyState icon={TriangleAlert} title="The ledger could not be loaded">
        Is the API running? Start it with <code>just dev</code>, then reload this page.
      </EmptyState>
    )
  }
  if (!data || !series) return <Skeleton className="h-60 w-full" />
  if (data.total === 0) {
    return (
      <EmptyState icon={BookOpen} title="No ledger lines">
        The ledger starts with the first postings of a session: the opening capital deposit is not journaled. Sessions journaled by older
        versions carry no ledger lines.
      </EmptyState>
    )
  }

  return (
    <div className="grid gap-3">
      {/* Results never show without their assumptions. */}
      <AssumptionsStrip
        assumptions={series.assumptions}
        firstSession={account.inception_date}
        lastSession={formatSession(series.points.at(-1)?.session)}
      />
      <p className="text-xs text-muted-foreground">
        {formatInteger(data.total)} journal entries. Each one balances: total debits equal total credits. The opening capital deposit is
        not journaled, and sessions journaled by older versions carry no ledger lines.
      </p>
      <LedgerTable entries={data.entries} page={page} pages={Math.ceil(data.total / PAGE)} onPage={setPage} />
    </div>
  )
}
