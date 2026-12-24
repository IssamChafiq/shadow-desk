import { CircleCheck, CircleDashed, CircleSlash, CircleX, Clock, type LucideIcon } from 'lucide-react'

import type { TodayAccount, TodayAccountState } from '@/api/generated/model'
import { Button } from '@/components/ui/button'
import { formatDateTime, formatSession } from '@/lib/format'
import { cn } from '@/lib/utils'

const STATES: Record<TodayAccountState, { icon: LucideIcon; word: string; tone: string }> = {
  done: { icon: CircleCheck, word: 'Done', tone: 'text-pnl-up' },
  waiting_for_data: { icon: Clock, word: 'Waiting for data', tone: 'text-amber-600 dark:text-amber-400' },
  failed: { icon: CircleX, word: 'Failed', tone: 'text-destructive' },
  not_run: { icon: CircleDashed, word: 'Not run', tone: 'text-amber-600 dark:text-amber-400' },
  not_started: { icon: CircleSlash, word: 'Not started', tone: 'text-muted-foreground' },
}

/** Why the blocking session of an account has no journal entry yet. */
function detail(account: TodayAccount): string {
  const session = `Session ${formatSession(account.blocking_date)}`
  switch (account.state) {
    case 'waiting_for_data': {
      const retry = account.status?.next_retry_at
      const missing = account.missing.join(', ') || account.status?.reason || 'bars'
      return `${session}: missing ${missing}.${retry ? ` Next retry ${formatDateTime(retry)}.` : ''}`
    }
    case 'failed':
      return `${session}: ${account.status?.reason ?? 'no reason was recorded'}`
    case 'not_started':
      return `No session has completed since inception. Last completed session: ${formatSession(account.target)}.`
    default:
      return `${session} has not run yet.`
  }
}

function Word({ state }: { state: TodayAccountState }) {
  const { icon: Icon, word, tone } = STATES[state]
  return (
    <span className={cn('flex items-center gap-1 font-medium', tone)}>
      <Icon className="size-4" aria-hidden /> {word}
    </span>
  )
}

interface StatusBannerProps {
  accounts: TodayAccount[]
  onRetry: (accountId: string) => void
  busy: boolean
}

/** Says whether the latest session ran: one line per account that is behind, or one "done" line. */
export function StatusBanner({ accounts, onRetry, busy }: StatusBannerProps) {
  const open = accounts.filter((account) => account.state !== 'done')
  const sessions = [...new Set(accounts.map((account) => account.target))].sort()
  return (
    <ul aria-label="Session status" className="divide-y rounded-lg border text-sm">
      {open.length === 0 ? (
        <li className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2">
          <Word state="done" />
          <span>Every account is up to date with its last completed session ({sessions.join(', ')}).</span>
        </li>
      ) : (
        open.map((account) => (
          <li key={account.account_id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2">
            <Word state={account.state} />
            <span className="font-medium">{account.name}</span>
            <span className="text-muted-foreground">{detail(account)}</span>
            {account.state === 'failed' && (
              <Button variant="outline" size="sm" className="ml-auto" disabled={busy} aria-label={`Retry ${account.name}`} onClick={() => onRetry(account.account_id)}>
                Retry
              </Button>
            )}
          </li>
        ))
      )}
    </ul>
  )
}
