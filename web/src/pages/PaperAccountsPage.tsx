import { Archive, Pencil, Plus, TriangleAlert, Wallet } from 'lucide-react'
import { useState } from 'react'

import { useListPaperAccounts } from '@/api/generated/endpoints/paper/paper'
import type { PaperAccountOut } from '@/api/generated/model'
import { EmptyState } from '@/components/EmptyState'
import { PageHeader } from '@/components/PageHeader'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { AccountDetails } from '@/features/paper/AccountDetails'
import { ArchiveDialog, RenameDialog } from '@/features/paper/AccountDialogs'
import { NewAccountDialog } from '@/features/paper/NewAccountDialog'
import { formatInteger, formatMoney, formatSession, formatSignedPercent } from '@/lib/format'
import { cn } from '@/lib/utils'

type Action = { kind: 'rename' | 'archive'; account: PaperAccountOut }

interface AccountsTableProps {
  accounts: PaperAccountOut[]
  selectedId: string | null
  onSelect: (id: string) => void
  onAction: (action: Action) => void
}

function AccountsTable({ accounts, selectedId, onSelect, onAction }: AccountsTableProps) {
  return (
    <div className="overflow-x-auto rounded-lg border">
      <Table aria-label="Paper accounts">
        <TableHeader>
          <TableRow>
            <TableHead>Account</TableHead>
            <TableHead>State</TableHead>
            <TableHead>Inception</TableHead>
            <TableHead className="text-right">Sessions</TableHead>
            <TableHead>Last session</TableHead>
            <TableHead className="text-right">Equity</TableHead>
            <TableHead className="text-right">Total return</TableHead>
            <TableHead className="sr-only">Actions</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {accounts.map((account) => (
            <TableRow key={account.id} data-state={account.id === selectedId ? 'selected' : undefined}>
              <TableCell className="font-medium">
                <span aria-hidden className="mr-2 inline-block size-3 rounded-full" style={{ backgroundColor: account.colour }} />
                <button
                  type="button"
                  className="underline-offset-4 hover:underline"
                  aria-pressed={account.id === selectedId}
                  onClick={() => onSelect(account.id)}
                >
                  {account.name}
                </button>
              </TableCell>
              <TableCell>
                <Badge variant={account.state === 'active' ? 'secondary' : 'outline'}>{account.state}</Badge>
              </TableCell>
              <TableCell className="num">{formatSession(account.inception_date)}</TableCell>
              <TableCell className="num text-right">{formatInteger(account.sessions)}</TableCell>
              <TableCell className="num">{formatSession(account.last_session)}</TableCell>
              <TableCell className="num text-right">{formatMoney(account.equity)}</TableCell>
              <TableCell className={cn('num text-right', account.total_return < 0 && 'text-pnl-down')}>
                {formatSignedPercent(account.total_return)}
              </TableCell>
              <TableCell className="text-right whitespace-nowrap">
                <Button variant="ghost" size="icon" aria-label={`Rename ${account.name}`} onClick={() => onAction({ kind: 'rename', account })}>
                  <Pencil className="size-4" />
                </Button>
                {account.state === 'active' && (
                  <Button variant="ghost" size="icon" aria-label={`Archive ${account.name}`} onClick={() => onAction({ kind: 'archive', account })}>
                    <Archive className="size-4" />
                  </Button>
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}

export function PaperAccountsPage() {
  const [showArchived, setShowArchived] = useState(false)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [action, setAction] = useState<Action | null>(null)
  const [creating, setCreating] = useState(false)
  const query = useListPaperAccounts(showArchived ? { include_archived: true } : undefined)
  const accounts = query.data?.status === 200 ? query.data.data : undefined
  const failed = query.isError || (query.data !== undefined && query.data.status !== 200)
  const selected = accounts?.find((a) => a.id === selectedId)

  return (
    <>
      <PageHeader
        title="Paper accounts"
        description="Forward simulations advanced one trading session per day."
        actions={
          <div className="flex items-center gap-4">
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" className="size-4 accent-primary" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} />
              Show archived
            </label>
            <Button onClick={() => setCreating(true)}>
              <Plus className="size-4" aria-hidden /> New account
            </Button>
          </div>
        }
      />
      {failed ? (
        <EmptyState icon={TriangleAlert} title="Paper accounts could not be loaded">
          Is the API running? Start it with <code>just dev</code>, then reload this page.
        </EmptyState>
      ) : !accounts ? (
        <Skeleton className="h-40 w-full" />
      ) : accounts.length === 0 ? (
        <EmptyState icon={Wallet} title="No paper accounts">
          Choose New account, or open a stored run and choose Promote to paper.
        </EmptyState>
      ) : (
        <div className="space-y-6">
          <AccountsTable accounts={accounts} selectedId={selectedId} onSelect={setSelectedId} onAction={setAction} />
          {selected && <AccountDetails account={selected} />}
        </div>
      )}
      {creating && <NewAccountDialog onClose={() => setCreating(false)} />}
      {action?.kind === 'rename' && <RenameDialog account={action.account} onClose={() => setAction(null)} />}
      {action?.kind === 'archive' && <ArchiveDialog account={action.account} onClose={() => setAction(null)} />}
    </>
  )
}
