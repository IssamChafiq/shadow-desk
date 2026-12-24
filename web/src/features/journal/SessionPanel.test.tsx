import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { JournalEntryView } from '@/api/generated/model'
import { SessionPanel } from '@/features/journal/SessionPanel'

// Synthetic FAKE entry.
const entry: JournalEntryView = {
  revision: 2,
  kind: 'recompute',
  backfilled: true,
  created_at: '2024-03-28T22:00:00Z',
  fills: [
    {
      symbol: 'FAKEA',
      side: 'buy',
      quantity: 10,
      fill_price: 101,
      reference_price: 100,
      commission: 1,
      slippage_cost: 10,
      session: '2024-03-27',
      decided_on: '2024-03-26',
      reason: 'fake cross up',
    },
  ],
  orders: [
    { symbol: 'FAKEB', side: 'sell', target_weight: 0, current_weight: 0.5, est_quantity: null, decided_on: '2024-03-27', reason: 'fake cross down' },
  ],
  positions: [{ symbol: 'FAKEA', quantity: 10, price: 102, value: 1020, weight: 0.0102 }],
  equity: { session: '2024-03-27', equity: 100_009, cash: 98_989, gross_exposure: 0.0102, net_exposure: 0.0102 },
  metrics: { equity_change: 9, daily_return: 0.00009 },
  bars: { FAKEA: { open: 100, high: 103, low: 99, close: 102, volume: 12_000 }, FAKEB: { close: null } },
  code_version: 'fake-version',
  data_revision_note: null,
  content_hash: 'fake-content',
  snapshot_hash: 'fake-snapshot',
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

function renderPanel(answer: () => Promise<Response>) {
  const fetch = vi.fn<typeof globalThis.fetch>(answer)
  vi.stubGlobal('fetch', fetch)
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SessionPanel accountId="pa-1" date="2024-03-27" />
    </QueryClientProvider>,
  )
  return fetch
}

const session = (accounts: unknown[]) => async () => json({ date: '2024-03-27', accounts })
const block = (name: string) => within(screen.getByRole('region', { name }))

afterEach(() => vi.unstubAllGlobals())

describe('Session panel', () => {
  it('shows what the journal holds for the account', async () => {
    const fetch = renderPanel(
      session([
        { account_id: 'pa-other', entry: null },
        { account_id: 'pa-1', entry },
      ]),
    )
    expect(await screen.findByText(/^Revision 2 · backfilled \(computed after the fact\)/)).toBeInTheDocument()
    expect(fetch).toHaveBeenCalledWith('/api/v1/sessions/2024-03-27', expect.anything())
    expect(block('Equity at the close').getByText(/Equity 100,009\.00 · cash 98,989\.00 · gross exposure 1\.02 %/)).toBeInTheDocument()
    expect(block('Fills').getByText('Buy 10 FAKEA at 101.00 · commission 1.00 · slippage 10.00')).toBeInTheDocument()
    expect(block('Fills').getByText('fake cross up')).toBeInTheDocument()
    expect(block('Orders queued for the next open').getByText('Sell FAKEB · target weight 0.00 % · estimated quantity —')).toBeInTheDocument()
    expect(block('Positions').getByRole('row', { name: 'FAKEA 10 102.00 1,020.00 1.02 %' })).toBeInTheDocument()
    expect(block('Bar values used').getByRole('row', { name: 'FAKEA 100 103 99 102 12,000' })).toBeInTheDocument()
    expect(block('Bar values used').getByRole('row', { name: 'FAKEB — — — — —' })).toBeInTheDocument()
    expect(screen.getByText('fake-version')).toBeInTheDocument()
    expect(screen.getByText('fake-snapshot')).toBeInTheDocument()
  })

  it('says when a day had no fills, orders, positions or bars', async () => {
    renderPanel(session([{ account_id: 'pa-1', entry: { ...entry, backfilled: false, fills: [], orders: [], positions: [], bars: {} } }]))
    expect(await screen.findByText(/^Revision 2 · live/)).toBeInTheDocument()
    expect(screen.getByText('No orders filled in this session.')).toBeInTheDocument()
    expect(screen.getByText('No orders were queued at this close.')).toBeInTheDocument()
    expect(screen.getByText('No open positions at this close.')).toBeInTheDocument()
    expect(screen.getByText('No bar values were recorded.')).toBeInTheDocument()
  })

  it('shows a loading state', () => {
    renderPanel(() => new Promise<Response>(() => {}))
    expect(document.querySelector('[data-slot="skeleton"]')).toBeInTheDocument()
  })

  it('says when the session cannot be loaded', async () => {
    renderPanel(async () => json({ title: 'Boom', status: 500 }, 500))
    expect(await screen.findByText('The session could not be loaded')).toBeInTheDocument()
  })

  it.each([
    ['the account is not listed', []],
    ['the account has no entry', [{ account_id: 'pa-1', entry: null }]],
  ])('says there is no entry when %s', async (_, accounts) => {
    renderPanel(session(accounts))
    expect(await screen.findByText('No entry for this session')).toBeInTheDocument()
  })
})
