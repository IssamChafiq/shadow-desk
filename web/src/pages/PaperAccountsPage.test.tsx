import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { EquityPointOut, PaperAccountOut, RunSummary } from '@/api/generated/model'
import { PaperAccountsPage } from '@/pages/PaperAccountsPage'

// jsdom has no canvas.
vi.mock('@/components/charts/EChart', () => ({ EChart: ({ label }: { label: string }) => <div role="img" aria-label={label} /> }))

// Synthetic FAKE* accounts.
function fakeAccount(over: Partial<PaperAccountOut> = {}): PaperAccountOut {
  return {
    id: 'pa-1',
    name: 'Trend',
    colour: '#4f46e5',
    state: 'active',
    calendar: 'XNYS',
    inception_date: '2024-03-01',
    initial_capital: 100000,
    source_run_id: 'r-fake',
    config_hash: 'abc',
    config: { strategy: 'sma_cross', symbols: ['FAKEA', 'FAKEB'], params: { fast: 10 }, start: '2024-03-01', end: '2024-03-28' },
    assumptions: {
      engine: 'reference',
      price_basis: 'raw_with_actions',
      fill_timing: 'next_open',
      fill_timing_label: 'Next open',
      commission: 'none',
      slippage: '5 bps',
      frictionless: false,
      rebalance_band: 0,
      fractional_shares: false,
      shorting: 'off',
      gross_cap: 1,
      risk_free: 'zero',
      trial_count: 1,
      research_family: 'sma_cross:FAKE',
    },
    created_at: '2024-03-01T00:00:00Z',
    archived_at: null,
    sessions: 19,
    last_session: '2024-03-28',
    equity: 98500,
    total_return: -0.015,
    ...over,
  }
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
type FetchFn = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>
let fetchMock: ReturnType<typeof vi.fn<FetchFn>>
let accounts: PaperAccountOut[]
let points: EquityPointOut[]
let runs: RunSummary[]

beforeEach(() => {
  accounts = [fakeAccount()]
  points = [{ session: '2024-03-28', equity: 98500, cash: 0, backfilled: true, revision: 1, daily_pnl: -1500, daily_return: -0.015 }]
  runs = [
    {
      run_id: 'r-fake',
      strategy: 'sma_cross',
      universe: null,
      symbols: 2,
      first_session: '2023-01-03',
      last_session: '2023-12-29',
      price_basis: 'adjusted',
      trials: { family: 'sma_cross:fake', trial_count: 1, dsr: 0.6, expected_max_sharpe: 0.4, post_vault: false },
    } as RunSummary,
  ]
  fetchMock = vi.fn<FetchFn>(async (input, init) => {
    const [first] = accounts
    const url = String(input)
    if (url.endsWith('/equity')) return json({ points })
    if (url.endsWith('/runs/defaults')) return json({ engines: [{ name: 'reference', label: 'Reference' }] })
    if (url.includes('/runs/r-fake')) return json({ run_id: 'r-fake', universe: null, symbols: ['FAKEA', 'FAKEB'], config: { strategy: 'sma_cross', price_basis: 'adjusted' }, trials: { family: 'sma_cross:fake', trial_count: 1, dsr: 0.6, expected_max_sharpe: 0.4, post_vault: false } })
    if (url.includes('/runs')) return json({ total: runs.length, items: runs })
    if (init?.method === 'POST') {
      accounts = [...accounts, fakeAccount({ id: 'pa-2', name: 'New one' })]
      return json({ account: accounts.at(-1), job_id: null }, 201)
    }
    if (init?.method === 'PATCH') {
      accounts = [{ ...first!, ...(JSON.parse(String(init.body)) as Partial<PaperAccountOut>) }]
      return json(accounts[0])
    }
    if (init?.method === 'DELETE') {
      accounts = [{ ...first!, state: 'archived' }]
      return json(accounts[0])
    }
    const all = String(input).includes('include_archived=true')
    return json(accounts.filter((a) => all || a.state === 'active'))
  })
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = createMemoryRouter([{ path: '/paper-accounts', element: <PaperAccountsPage /> }], { initialEntries: ['/paper-accounts'] })
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

const callsWith = (method: string) => fetchMock.mock.calls.filter(([, init]) => init?.method === method)

describe('PaperAccountsPage', () => {
  it('lists accounts and shows the details of the selected one', async () => {
    const user = userEvent.setup()
    renderPage()
    const row = (await screen.findByRole('button', { name: 'Trend' })).closest('tr')!
    for (const text of ['active', '2024-03-01', '19', '2024-03-28', '98,500.00', '−1.50 %']) {
      expect(within(row).getByText(text)).toBeInTheDocument()
    }
    await user.click(screen.getByRole('button', { name: 'Trend' }))
    const details = screen.getByRole('region', { name: 'Details of Trend' })
    expect(within(details).getByText('sma_cross on FAKEA, FAKEB (fast=10)')).toBeInTheDocument()
    expect(within(details).getByRole('link', { name: 'Source run r-fake' })).toHaveAttribute('href', '/runs/r-fake')
    expect(within(details).getByLabelText('Assumptions')).toHaveTextContent('2024-03-01 → 2024-03-28')
  })

  it('handles an account with no session yet', async () => {
    accounts = [fakeAccount({ sessions: 0, last_session: null, source_run_id: null, equity: 100000, total_return: 0 })]
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Trend' }))
    expect(screen.getByLabelText('Assumptions')).toHaveTextContent('2024-03-01 → —')
    expect(screen.getByText('Created from a config, not from a stored run.')).toBeInTheDocument()
  })

  it('charts the equity of the selected account', async () => {
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Trend' }))
    expect(await screen.findByRole('img', { name: 'Equity of Trend' })).toBeInTheDocument()
  })

  it('says so before the first session instead of drawing an empty chart', async () => {
    points = []
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Trend' }))
    expect(await screen.findByText('No sessions yet. The equity curve starts with the first one.')).toBeInTheDocument()
    expect(screen.queryByRole('img', { name: 'Equity of Trend' })).not.toBeInTheDocument()
  })

  it('creates an account from a stored run', async () => {
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'New account' }))
    await user.click(await screen.findByRole('button', { name: /r-fake/ }))
    await user.click(await screen.findByRole('button', { name: 'Create account' }))
    expect(await screen.findByRole('button', { name: 'New one' })).toBeInTheDocument()
    expect(JSON.parse(String(callsWith('POST')[0]?.[1]?.body))).toMatchObject({ run_id: 'r-fake', price_basis: 'raw_with_actions' })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('handles having no stored run, and runs that cannot be loaded', async () => {
    runs = []
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'New account' }))
    expect(await screen.findByText(/No stored runs yet/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Close' }))

    fetchMock.mockImplementation(async () => json({ title: 'Server error', status: 500 }, 500))
    await user.click(screen.getByRole('button', { name: 'New account' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Runs could not be loaded')
  })

  it('shows the empty state', async () => {
    accounts = []
    renderPage()
    expect(await screen.findByRole('heading', { name: 'No paper accounts' })).toBeInTheDocument()
  })

  it('shows an error when the list cannot be loaded', async () => {
    fetchMock.mockImplementation(async () => json({ title: 'Server error', status: 500 }, 500))
    renderPage()
    expect(await screen.findByRole('heading', { name: 'Paper accounts could not be loaded' })).toBeInTheDocument()
  })

  it('renames with a trimmed name', async () => {
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Rename Trend' }))
    const name = screen.getByLabelText('Name')
    await user.clear(name)
    await user.type(name, '  Momentum  ')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('button', { name: 'Momentum' })).toBeInTheDocument()
    expect(JSON.parse(String(callsWith('PATCH')[0]?.[1]?.body))).toEqual({ name: 'Momentum', colour: '#4f46e5' })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('keeps the rename dialog open on a 422', async () => {
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Rename Trend' }))
    fetchMock.mockImplementation(async () =>
      json({ title: 'Invalid request', status: 422, errors: [{ loc: ['body', 'name'], msg: 'an account needs a name', type: 'value_error' }] }, 422),
    )
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('an account needs a name')
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('archives only after confirmation, and lists it again with "show archived"', async () => {
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Archive Trend' }))
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(callsWith('DELETE')).toHaveLength(0)

    await user.click(screen.getByRole('button', { name: 'Archive Trend' }))
    await user.click(screen.getByRole('button', { name: 'Archive account' }))
    expect(await screen.findByRole('heading', { name: 'No paper accounts' })).toBeInTheDocument()
    await waitFor(() => expect(callsWith('DELETE')).toHaveLength(1))

    await user.click(screen.getByRole('checkbox', { name: 'Show archived' }))
    expect(await screen.findByText('archived')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Archive Trend' })).not.toBeInTheDocument()
  })
})
