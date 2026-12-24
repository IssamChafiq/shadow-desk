import { QueryClient } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { JobRecord, NotificationOut, PaperAccountOut, TodayAccount } from '@/api/generated/model'
import { AppProviders } from '@/AppProviders'
import { routes } from '@/routes'

// jsdom has no canvas.
vi.mock('@/components/charts/EChart', () => ({ EChart: ({ label }: { label: string }) => <div role="img" aria-label={label} /> }))

// Synthetic FAKE accounts.
function today(over: Partial<TodayAccount> = {}): TodayAccount {
  return {
    account_id: 'pa-1',
    name: 'Fake trend',
    colour: '#4f46e5',
    target: '2024-03-28',
    state: 'done',
    blocking_date: null,
    status: null,
    missing: [],
    latest: { streaks: { current_direction: 'down', current_length: 2, longest_down: 2, longest_up: 1 } } as TodayAccount['latest'],
    latest_date: '2024-03-28',
    daily_pnl: -125.5,
    daily_return: -0.00125,
    ...over,
  }
}

const behind = (state: TodayAccount['state'], over: Partial<TodayAccount> = {}) => today({ state, blocking_date: '2024-03-28', ...over })
const record = { attempts: 1, stale: false, next_retry_at: null, reason: null }

const details = {
  id: 'pa-1',
  inception_date: '2024-03-01',
  assumptions: {
    engine: 'reference',
    price_basis: 'raw_with_actions',
    fill_timing: 'next_open',
    fill_timing_label: 'Next open',
    commission: 'none',
    slippage: '5 bps',
    trial_count: 3,
    research_family: 'sma_cross:FAKE',
  },
} as PaperAccountOut

const job = {
  id: 'j1',
  kind: 'paper_session',
  lane: 'data',
  title: "Run today's paper session",
  state: 'succeeded',
  progress: 1,
  created_at: '2024-03-28T22:00:00Z',
  finished_at: '2024-03-28T22:00:05Z',
  cancel_requested: false,
  events: [],
} as unknown as JobRecord

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
type FetchFn = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>
let fetchMock: ReturnType<typeof vi.fn<FetchFn>>
let accounts: TodayAccount[]
let submitted: boolean
let notifications: NotificationOut[]

beforeEach(() => {
  sessionStorage.clear()
  localStorage.clear()
  accounts = [today()]
  submitted = false
  notifications = []
  fetchMock = vi.fn<FetchFn>(async (input) => {
    const url = String(input)
    if (url === '/api/v1/sessions/today') return json({ accounts })
    if (url === '/api/v1/sessions/run-today') {
      submitted = true
      accounts = [today()]
      return json({ job_id: 'j1', state: 'queued' }, 202)
    }
    if (url.startsWith('/api/v1/jobs?')) return json(submitted ? [job] : [])
    if (url === '/api/v1/jobs/j1') return json(job)
    if (url.endsWith('/equity')) return json({ points: [{ session: '2024-03-28', equity: 98500, cash: 0, backfilled: true, revision: 1 }] })
    if (url.startsWith('/api/v1/paper-accounts')) return json([details])
    if (url === '/api/v1/notifications') return json({ items: notifications, unread: notifications.filter((n) => !n.read_at).length })
    if (url === '/api/v1/notifications/7/read') {
      notifications = notifications.map((n) => ({ ...n, read_at: '2024-03-28T23:00:00Z' }))
      return json(notifications[0])
    }
    return json({ title: 'Not Found', status: 404 }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
  // Radix ScrollArea observes its size once the pointer is over it; jsdom cannot.
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  )
})

afterEach(() => vi.unstubAllGlobals())

function renderPage() {
  const router = createMemoryRouter(routes, { initialEntries: ['/'] })
  render(
    <AppProviders client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <RouterProvider router={router} />
    </AppProviders>,
  )
}

const banner = () => screen.findByRole('list', { name: 'Session status' })
const posts = () => fetchMock.mock.calls.filter(([url]) => String(url) === '/api/v1/sessions/run-today')
const todayCalls = () => fetchMock.mock.calls.filter(([url]) => String(url) === '/api/v1/sessions/today').length

describe('Today page', () => {
  it('shows one done line, the card figures and assumptions, and no Run today', async () => {
    renderPage()
    expect(await banner()).toHaveTextContent('Done')
    const card = await screen.findByRole('region', { name: 'Fake trend' })
    expect(card).toHaveTextContent('−125.50')
    expect(card).toHaveTextContent('−0.13 %')
    expect(card).toHaveTextContent('2 down days in a row')
    expect(await within(card).findByRole('img', { name: 'Equity of Fake trend' })).toBeInTheDocument()
    expect(card).toHaveTextContent('Dashed grey: backfilled.')
    await waitFor(() => expect(within(card).getByLabelText('Assumptions')).toHaveTextContent('#3 in sma_cross:FAKE'))
    expect(screen.queryByRole('button', { name: 'Run today' })).not.toBeInTheDocument()
  })

  it.each([
    [
      behind('waiting_for_data', { missing: ['FAKEA', 'FAKEB'], status: { ...record, status: 'waiting_for_data', next_retry_at: '2024-03-28T22:30:00Z' } }),
      ['Waiting for data', 'missing FAKEA, FAKEB', 'Next retry'],
      true,
    ],
    [behind('failed', { status: { ...record, status: 'failed', reason: 'gave up after 4 attempts' } }), ['Failed', 'gave up after 4 attempts'], true],
    [behind('not_run'), ['Not run', 'Session 2024-03-28 has not run yet'], true],
    [today({ state: 'not_started', latest: null, latest_date: null, daily_pnl: null, daily_return: null }), ['Not started', 'since inception'], false],
  ])('explains an account that is behind (%#)', async (account, texts, runnable) => {
    accounts = [account, today({ account_id: 'pa-2', name: 'Fake other' })]
    renderPage()
    const list = await banner()
    for (const text of texts) expect(list).toHaveTextContent(text)
    expect(within(list).getAllByRole('listitem')).toHaveLength(1)
    expect(screen.queryByRole('button', { name: 'Run today' }) !== null).toBe(runnable)
  })

  it('runs today, shows the job and refetches when it finishes', async () => {
    accounts = [behind('not_run')]
    const user = userEvent.setup()
    renderPage()
    await banner()
    await user.click(screen.getByRole('button', { name: 'Run today' }))
    expect(await screen.findByLabelText("Job Run today's paper session")).toBeInTheDocument()
    await waitFor(async () => expect(await banner()).toHaveTextContent('Done'))
    expect(todayCalls()).toBeGreaterThan(1)
    expect(posts()[0]![1]?.body).toBeUndefined()
  })

  it('retries only the failed account', async () => {
    accounts = [behind('failed', { status: { ...record, status: 'failed' } })]
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Retry Fake trend' }))
    await waitFor(() => expect(posts()).toHaveLength(1))
    expect(JSON.parse(String(posts()[0]![1]?.body))).toEqual({ accounts: ['pa-1'] })
  })

  it('links to Paper accounts when there are none', async () => {
    accounts = []
    renderPage()
    expect(await screen.findByText('No paper accounts yet')).toBeInTheDocument()
    expect(within(screen.getByRole('main')).getByRole('link', { name: 'Paper accounts' })).toHaveAttribute('href', '/paper-accounts')
  })

  it('hides the figures when their assumptions cannot be loaded', async () => {
    const answer = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation(async (input, init) =>
      /paper-accounts(\?|$)/.test(String(input)) ? json({ title: 'Boom', status: 500 }, 500) : answer(input, init),
    )
    renderPage()
    expect(await banner()).toHaveTextContent('Done')
    expect(await screen.findByText(/leaderboard could not be loaded/)).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Fake trend' })).not.toBeInTheDocument()
  })

  it('says when today cannot be loaded', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json({ title: 'Boom', status: 500 }, 500)))
    renderPage()
    expect(await screen.findByText('Today could not be loaded')).toBeInTheDocument()
  })

  it('lists fills, queued orders and notable events under their session date', async () => {
    const entry = {
      fills: [{ side: 'buy', symbol: 'FAKEA', quantity: 12, fill_price: 101.5, commission: 0, slippage_cost: 0.61, reason: 'fast above slow' }],
      orders: [{ side: 'sell', symbol: 'FAKEB', target_weight: 0.25, est_quantity: null, reason: 'trend broke' }],
    }
    const events = [{ kind: 'drawdown', session: '2024-03-28', symbol: null, title: 'Drawdown past 10 %', detail: 'Below the last peak.', value: -0.1234 }]
    accounts = [today({ latest: { ...today().latest!, entry, events } as unknown as TodayAccount['latest'] })]
    renderPage()
    const fills = await screen.findByRole('region', { name: 'What happened today' })
    expect(fills).toHaveTextContent('Fake trend · session 2024-03-28')
    expect(fills).toHaveTextContent('Buy 12 FAKEA at 101.50 · commission 0.00 · slippage 0.61')
    expect(fills).toHaveTextContent('fast above slow')
    const orders = screen.getByRole('region', { name: 'Queued for tomorrow' })
    expect(orders).toHaveTextContent('Sell FAKEB · target weight 25.00 % · estimated quantity —')
    expect(orders).toHaveTextContent('trend broke')
    const notable = screen.getByRole('region', { name: 'Notable events' })
    expect(notable).toHaveTextContent('Drawdown past 10 %')
    expect(notable).toHaveTextContent('Below the last peak.')
    expect(notable).not.toHaveTextContent('1234')
  })

  it('says when a section has nothing to show', async () => {
    renderPage()
    expect(await screen.findByRole('region', { name: 'What happened today' })).toHaveTextContent('No orders filled in the session of 2024-03-28.')
    expect(screen.getByRole('region', { name: 'Queued for tomorrow' })).toHaveTextContent('No orders were queued')
    expect(screen.getByRole('region', { name: 'Notable events' })).toHaveTextContent('Nothing notable')
  })

  it('says when no session has been journaled', async () => {
    accounts = [today({ state: 'not_started', latest: null, latest_date: null })]
    renderPage()
    expect(await screen.findByRole('region', { name: 'Notable events' })).toHaveTextContent('No session has been journaled yet.')
  })

  it('counts unread notifications and refetches after marking one read', async () => {
    notifications = [
      { id: 7, level: 'warning', title: 'Fake trend: waiting for data', body: 'bars missing: FAKEA', account_id: 'pa-1', session: '2024-03-28', created_at: '2024-03-28T22:00:00Z', read_at: null },
    ]
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Notifications, 1 unread' }))
    expect(await screen.findByRole('list', { name: 'Notification list' })).toHaveTextContent('bars missing: FAKEA')
    await user.click(screen.getByRole('button', { name: 'Mark as read: Fake trend: waiting for data' }))
    await waitFor(() => expect(screen.queryByRole('button', { name: /^Mark as read/ })).not.toBeInTheDocument())
    await user.keyboard('{Escape}')
    expect(await screen.findByRole('button', { name: 'Notifications' })).toBeInTheDocument()
  })

  it('shows an empty notification list', async () => {
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Notifications' }))
    expect(await screen.findByText('No notifications yet.')).toBeInTheDocument()
  })
})
