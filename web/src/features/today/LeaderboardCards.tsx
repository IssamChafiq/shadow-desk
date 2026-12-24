import type { PaperAccountOut, TodayAccount } from '@/api/generated/model'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { PaperEquityChart } from '@/features/paper/PaperEquityChart'
import { AssumptionsStrip } from '@/features/runs/AssumptionsStrip'
import { formatMoney, formatSession, formatSignedPercent } from '@/lib/format'
import { cn } from '@/lib/utils'

function signedMoney(value: number | null): string {
  if (value == null) return '—'
  const sign = value > 0 ? '+' : value < 0 ? '−' : ''
  return `${sign}${formatMoney(Math.abs(value))}`
}

/** Consecutive up or down days up to the newest journaled session. */
function streak(account: TodayAccount): string {
  const streaks = account.latest?.streaks
  if (!streaks?.current_length) return 'No streak'
  const days = streaks.current_length === 1 ? 'day' : 'days'
  return `${streaks.current_length} ${streaks.current_direction} ${days} in a row`
}

interface LeaderboardCardsProps {
  accounts: TodayAccount[]
  /** The same accounts from the paper accounts list, for their assumptions and inception. */
  details: PaperAccountOut[]
}

/** One card per account, best return on its latest session first. */
export function LeaderboardCards({ accounts, details }: LeaderboardCardsProps) {
  const ranked = [...accounts].sort((a, b) => (b.daily_return ?? -Infinity) - (a.daily_return ?? -Infinity))
  return (
    <ol aria-label="Leaderboard" className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
      {ranked.map((account) => {
        const info = details.find((d) => d.id === account.account_id)
        return (
          <li key={account.account_id}>
            <Card role="region" aria-label={account.name} className="h-full border-t-4" style={{ borderTopColor: account.colour }}>
              <CardHeader>
                <CardTitle>{account.name}</CardTitle>
              </CardHeader>
              <CardContent className="space-y-3 text-sm">
                <div>
                  <p className={cn('num text-2xl font-semibold', (account.daily_pnl ?? 0) < 0 && 'text-pnl-down')}>
                    {signedMoney(account.daily_pnl)} <span className="text-base">{formatSignedPercent(account.daily_return)}</span>
                  </p>
                  <p className="text-muted-foreground">
                    {account.latest_date ? `P&L on ${formatSession(account.latest_date)}` : 'No session yet'} · {streak(account)}
                  </p>
                </div>
                <PaperEquityChart accountId={account.account_id} name={account.name} sparkline={account.colour} />
                {info && (
                  <AssumptionsStrip assumptions={info.assumptions} firstSession={info.inception_date} lastSession={formatSession(account.latest_date)} />
                )}
              </CardContent>
            </Card>
          </li>
        )
      })}
    </ol>
  )
}
