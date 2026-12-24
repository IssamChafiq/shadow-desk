import type { ReactNode } from 'react'

import type { JournalEntryView, TodayAccount } from '@/api/generated/model'
import { formatMoney, formatNumber, formatPercent, formatSession } from '@/lib/format'

interface Row {
  head: string
  text: string
}

interface SectionProps {
  title: string
  accounts: TodayAccount[]
  rows: (account: TodayAccount) => Row[]
  /** What to say when no account has a row; gets the session dates looked at. */
  empty: (sessions: string) => string
}

/** One block per account that has something to show, headed by the session it comes from. */
function Section({ title, accounts, rows, empty }: SectionProps) {
  const sessions = [...new Set(accounts.flatMap((a) => a.latest_date ?? []))].sort()
  const blocks = accounts.map((account) => ({ account, items: rows(account) })).filter((b) => b.items.length > 0)
  let body: ReactNode
  if (sessions.length === 0) body = <p className="text-muted-foreground">No session has been journaled yet.</p>
  else if (blocks.length === 0) body = <p className="text-muted-foreground">{empty(sessions.join(', '))}</p>
  else
    body = blocks.map(({ account, items }) => (
      <div key={account.account_id} className="rounded-lg border border-l-4" style={{ borderLeftColor: account.colour }}>
        <h3 className="border-b px-3 py-2 font-medium">
          {account.name} <span className="num font-normal text-muted-foreground">· session {formatSession(account.latest_date)}</span>
        </h3>
        <ul className="divide-y">
          {items.map((item, index) => (
            <li key={index} className="px-3 py-2">
              <p className="num">{item.head}</p>
              <p className="text-muted-foreground">{item.text}</p>
            </li>
          ))}
        </ul>
      </div>
    ))
  return (
    <section aria-label={title} className="space-y-2 text-sm">
      <h2 className="text-base font-semibold">{title}</h2>
      {body}
    </section>
  )
}

const SIDE = { buy: 'Buy', sell: 'Sell' } as const

function fillRows(entry: JournalEntryView | null | undefined): Row[] {
  return (entry?.fills ?? []).map((fill) => ({
    head: `${SIDE[fill.side]} ${formatNumber(fill.quantity, 4)} ${fill.symbol} at ${formatMoney(fill.fill_price)} · commission ${formatMoney(fill.commission)} · slippage ${formatMoney(fill.slippage_cost)}`,
    text: fill.reason,
  }))
}

function orderRows(entry: JournalEntryView | null | undefined): Row[] {
  return (entry?.orders ?? []).map((order) => ({
    head: `${SIDE[order.side]} ${order.symbol} · target weight ${formatPercent(order.target_weight)} · estimated quantity ${formatNumber(order.est_quantity, 4)}`,
    text: order.reason,
  }))
}

/** Fills, queued orders and notable events of each account's latest journaled session. */
export function Activity({ accounts }: { accounts: TodayAccount[] }) {
  return (
    <>
      <Section
        title="What happened today"
        accounts={accounts}
        rows={(a) => fillRows(a.latest?.entry)}
        empty={(sessions) => `No orders filled in the session of ${sessions}.`}
      />
      <Section
        title="Queued for tomorrow"
        accounts={accounts}
        rows={(a) => orderRows(a.latest?.entry)}
        empty={(sessions) => `No orders were queued at the close of ${sessions}.`}
      />
      <Section
        title="Notable events"
        accounts={accounts}
        rows={(a) => (a.latest?.events ?? []).map((event) => ({ head: event.title, text: event.detail }))}
        empty={(sessions) => `Nothing notable in the session of ${sessions}.`}
      />
    </>
  )
}
