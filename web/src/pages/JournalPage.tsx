import { CalendarDays, ChevronLeft, ChevronRight, TriangleAlert } from 'lucide-react'
import { Link, useSearchParams } from 'react-router'

import { useGetPaperEquity, useListPaperAccounts } from '@/api/generated/endpoints/paper/paper'
import type { PaperAccountOut } from '@/api/generated/model'
import { CalendarHeatmap } from '@/components/charts/CalendarHeatmap'
import { EmptyState } from '@/components/EmptyState'
import { PageHeader } from '@/components/PageHeader'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { JournalLedger } from '@/features/journal/JournalLedger'
import { SessionPanel } from '@/features/journal/SessionPanel'
import { AssumptionsStrip } from '@/features/runs/AssumptionsStrip'
import { formatSession, formatSignedMoney, formatSignedPercent } from '@/lib/format'

interface AccountCalendarProps {
  account: PaperAccountOut
  /** The session asked for in the URL; ignored unless the account journaled it. */
  date: string | null
  onSelect: (date: string) => void
}

function AccountCalendar({ account, date, onSelect }: AccountCalendarProps) {
  const query = useGetPaperEquity(account.id)
  const data = query.data?.status === 200 ? query.data.data : undefined

  if (query.isError || (query.data && !data)) {
    return (
      <EmptyState icon={TriangleAlert} title="The journal could not be loaded">
        Is the API running? Start it with <code>just dev</code>, then reload this page.
      </EmptyState>
    )
  }
  if (!data) return <Skeleton className="h-60 w-full" />
  const { points } = data
  if (points.length === 0) {
    return (
      <EmptyState icon={CalendarDays} title="No recorded sessions">
        This account has no journal entry yet. The calendar starts with its first session.
      </EmptyState>
    )
  }

  const index = points.findIndex((p) => p.session === date)
  const selected = points[index]
  const previous = selected ? points[index - 1] : points.at(-1)
  const next = selected ? points[index + 1] : points[0]
  const backfilled = points.filter((p) => p.backfilled).length

  return (
    <div className="space-y-4">
      {/* Results never show without their assumptions. */}
      <AssumptionsStrip assumptions={data.assumptions} firstSession={account.inception_date} lastSession={formatSession(points.at(-1)!.session)} />
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="outline" size="sm" disabled={!previous} onClick={() => previous && onSelect(previous.session)}>
          <ChevronLeft className="size-4" aria-hidden /> Previous session
        </Button>
        <Button variant="outline" size="sm" disabled={!next} onClick={() => next && onSelect(next.session)}>
          Next session <ChevronRight className="size-4" aria-hidden />
        </Button>
        <p aria-live="polite" className="num text-sm">
          {selected
            ? `${selected.session} · P&L ${formatSignedMoney(selected.daily_pnl)} · ${formatSignedPercent(selected.daily_return)} · revision ${selected.revision} · ${selected.backfilled ? 'backfilled' : 'live'}`
            : 'No session selected.'}
        </p>
      </div>
      <CalendarHeatmap points={points} selected={selected?.session} onSelect={onSelect} label={`Daily P&L of ${account.name}`} />
      <p className="text-xs text-muted-foreground">
        Daily P&amp;L in account currency, on a colour scale centred on zero. Dashed outline: backfilled (computed after the fact),{' '}
        {backfilled} of {points.length} sessions.
      </p>
      {selected && <SessionPanel accountId={account.id} date={selected.session} />}
    </div>
  )
}

/** Journal: one account's daily P&L on a calendar, and its ledger. Account, date and tab live in the URL. */
export function JournalPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  // Archived accounts stay listed: their journal is still the record.
  const query = useListPaperAccounts({ include_archived: true })
  const accounts = query.data?.status === 200 ? query.data.data : undefined
  const failed = query.isError || (query.data !== undefined && !accounts)
  const account = accounts?.find((a) => a.id === searchParams.get('account')) ?? accounts?.[0]

  // The calendar is the default, so only the ledger is named in the URL.
  const tab = searchParams.get('tab') === 'ledger' ? 'ledger' : 'calendar'

  const selectAccount = (id: string) => setSearchParams(tab === 'ledger' ? { account: id, tab } : { account: id })
  const selectTab = (value: string) =>
    setSearchParams(
      (params) => {
        if (value === 'calendar') params.delete('tab')
        else params.set('tab', value)
        return params
      },
      { replace: true },
    )
  const selectDate = (date: string) => account && setSearchParams({ account: account.id, date }, { replace: true })

  return (
    <>
      <PageHeader title="Journal" description="The immutable record of every session, day by day." />
      {failed ? (
        <EmptyState icon={TriangleAlert} title="Paper accounts could not be loaded">
          Is the API running? Start it with <code>just dev</code>, then reload this page.
        </EmptyState>
      ) : !accounts ? (
        <Skeleton className="h-60 w-full" />
      ) : !account ? (
        <EmptyState icon={CalendarDays} title="No paper accounts yet">
          Create one on the{' '}
          <Link to="/paper-accounts" className="underline underline-offset-2">
            Paper accounts
          </Link>{' '}
          page. Its sessions are journaled here.
        </EmptyState>
      ) : (
        <div className="space-y-4">
          <div className="flex items-center gap-2">
            <Label htmlFor="journal-account">Account</Label>
            <Select value={account.id} onValueChange={selectAccount}>
              <SelectTrigger id="journal-account" className="w-64">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {accounts.map((a) => (
                  <SelectItem key={a.id} value={a.id}>
                    {a.state === 'archived' ? `${a.name} (archived)` : a.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <Tabs value={tab} onValueChange={selectTab}>
            <TabsList>
              <TabsTrigger value="calendar">Calendar</TabsTrigger>
              <TabsTrigger value="ledger">Ledger</TabsTrigger>
            </TabsList>
            <TabsContent value="calendar" className="mt-4">
              <AccountCalendar account={account} date={searchParams.get('date')} onSelect={selectDate} />
            </TabsContent>
            <TabsContent value="ledger" className="mt-4">
              <JournalLedger key={account.id} account={account} />
            </TabsContent>
          </Tabs>
        </div>
      )}
    </>
  )
}
