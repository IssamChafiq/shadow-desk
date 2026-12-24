import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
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

let recomputeAnswer: () => Response

function renderPanel(answer: typeof globalThis.fetch | (() => Promise<Response>)) {
  const fetch = vi.fn<typeof globalThis.fetch>(async (input, init) => {
    const url = String(input)
    if (url.startsWith('/api/v1/sessions/recompute')) return recomputeAnswer()
    if (url.startsWith('/api/v1/jobs')) return json([])
    if (url.startsWith('/api/v1/sessions/')) return answer(input, init)
    return json({ title: 'Not Found', status: 404 }, 404)
  })
  vi.stubGlobal('fetch', fetch)
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SessionPanel accountId="pa-1" date="2024-03-27" />
    </QueryClientProvider>,
  )
  return fetch
}

/** The account's part of `GET /sessions/{date}` with one revision. */
const detail = (current: JournalEntryView, extra: object = {}) => ({
  account_id: 'pa-1',
  entry: current,
  all_revisions: [current],
  diffs: [],
  data_changes: [],
  status: null,
  ...extra,
})
const session = (accounts: unknown[]) => async () => json({ date: '2024-03-27', accounts })
const block = (name: string) => within(screen.getByRole('region', { name }))

afterEach(() => vi.unstubAllGlobals())

describe('Session panel', () => {
  it('shows what the journal holds for the account', async () => {
    const fetch = renderPanel(
      session([
        { account_id: 'pa-other', entry: null },
        detail(entry),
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
    renderPanel(session([detail({ ...entry, backfilled: false, fills: [], orders: [], positions: [], bars: {} })]))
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
    expect(screen.queryByRole('button', { name: 'Recompute' })).not.toBeInTheDocument()
  })

  it('lists one revision without differences or a stale mark', async () => {
    renderPanel(session([detail(entry)]))
    expect(await screen.findByText('Only one revision: this session has not been recomputed.')).toBeInTheDocument()
    expect(screen.getByText('No bar value differs between revisions.')).toBeInTheDocument()
    expect(screen.getByText('The stored bars still match the current revision.')).toBeInTheDocument()
    expect(screen.queryByText('Stale session')).not.toBeInTheDocument()
  })

  it('compares revisions, shows both kinds of data change and the stale mark', async () => {
    const first: JournalEntryView = { ...entry, revision: 1, kind: 'live', snapshot_hash: 'fake-old' }
    const second = { ...entry, equity: { ...entry.equity, equity: 100_020 }, data_revision_note: 'recomputed after revision 1: result changed' }
    renderPanel(
      session([
        detail(second, {
          all_revisions: [first, second],
          diffs: [
            {
              from_revision: 1,
              to_revision: 2,
              equity_before: 100_009,
              equity_after: 100_020,
              changed: ['equity', 'bars', 'snapshot'],
              bar_changes: [{ symbol: 'FAKEA', field: 'close', old: 101, new: 102 }],
            },
          ],
          data_changes: [{ symbol: 'FAKEA', field: 'high', old: 103, new: null }],
          status: { status: 'done', reason: 'stale_after_recompute', attempts: 1, next_retry_at: null, stale: true },
        }),
      ]),
    )
    expect(await screen.findByText('Stale session')).toBeInTheDocument()
    expect(screen.getByText(/the saved engine state \(snapshot\) changed/)).toBeInTheDocument()
    expect(screen.getByText('recomputed after revision 1: result changed')).toBeInTheDocument()
    const table = (name: string) => within(screen.getByRole('table', { name }))
    expect(table('Revision 1 to 2').getByRole('row', { name: 'equity · equity 100,009.00 100,020.00' })).toBeInTheDocument()
    expect(table('Bar values changed between revisions').getByRole('row', { name: '1 to 2 FAKEA close 101 102' })).toBeInTheDocument()
    expect(table('Journal bars against the bars stored now').getByRole('row', { name: 'FAKEA high 103 —' })).toBeInTheDocument()
  })

  it.each([
    [404, '2024-03-27 has no journal entry to recompute'],
    [409, 'account pa-1 is archived'],
  ])('keeps the dialog open and shows a %s problem', async (status, message) => {
    const user = userEvent.setup()
    recomputeAnswer = () => json({ title: 'Problem', status, detail: message }, status)
    const fetch = renderPanel(session([detail(entry)]))
    await user.click(await screen.findByRole('button', { name: 'Recompute' }))
    const dialog = within(screen.getByRole('dialog'))
    expect(dialog.getByText(/The old revision is kept/)).toBeInTheDocument()
    await user.click(dialog.getByRole('button', { name: 'Create new revision' }))
    expect(await dialog.findByRole('alert')).toHaveTextContent(message)
    const post = fetch.mock.calls.find(([url]) => String(url).endsWith('/recompute'))
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ account_id: 'pa-1', date: '2024-03-27' })
  })
})
