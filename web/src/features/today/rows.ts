import type { JournalEntryView } from '@/api/generated/model'
import { formatMoney, formatNumber, formatPercent } from '@/lib/format'

/** One fill or queued order as two lines of text: what, then why. */
export interface Row {
  head: string
  text: string
}

const SIDE = { buy: 'Buy', sell: 'Sell' } as const

export function fillRows(entry: JournalEntryView | null | undefined): Row[] {
  return (entry?.fills ?? []).map((fill) => ({
    head: `${SIDE[fill.side]} ${formatNumber(fill.quantity, 4)} ${fill.symbol} at ${formatMoney(fill.fill_price)} · commission ${formatMoney(fill.commission)} · slippage ${formatMoney(fill.slippage_cost)}`,
    text: fill.reason,
  }))
}

export function orderRows(entry: JournalEntryView | null | undefined): Row[] {
  return (entry?.orders ?? []).map((order) => ({
    head: `${SIDE[order.side]} ${order.symbol} · target weight ${formatPercent(order.target_weight)} · estimated quantity ${formatNumber(order.est_quantity, 4)}`,
    text: order.reason,
  }))
}
