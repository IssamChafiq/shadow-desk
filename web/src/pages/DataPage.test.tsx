import { QueryClient } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AppProviders } from '@/AppProviders'
import { routes } from '@/routes'

// Synthetic fixtures (FAKE* symbols): never real market data.
const UNIVERSES = [
  {
    name: 'core_etf_us',
    version: 1,
    versions: [1],
    kind: 'etf',
    description: 'Test ETFs',
    symbols: ['FAKEA', 'FAKEB'],
    pairs: [],
    selection_date: null,
    created: '2026-12-18',
    source: 'builtin',
    notes: '',
    survivorship_warning: null,
  },
  {
    name: 'megacap_us',
    version: 1,
    versions: [1],
    kind: 'stock',
    description: 'Test stocks',
    symbols: ['FAKEC'],
    pairs: [],
    selection_date: '2026-12-18',
    created: '2026-12-18',
    source: 'builtin',
    notes: '',
    survivorship_warning: 'Built from today\'s constituents (survivorship bias).',
  },
]

const COVERAGE = {
  universe: { name: 'core_etf_us', version: 1 },
  latest_session: '2026-12-17',
  items: [
    {
      symbol: 'FAKEA',
      provider: 'yfinance',
      first_date: '2010-01-04',
      last_date: '2026-12-17',
      bars: 4268,
      years: 16.96,
      last_ingested_at: '2026-12-18T22:00:00Z',
      quality: 'warn',
      quality_checked_at: '2026-12-18T22:00:00Z',
      content_hash: 'a'.repeat(64),
      up_to_date: true,
    },
    {
      symbol: 'FAKEB',
      provider: null,
      first_date: null,
      last_date: null,
      bars: 0,
      years: 0,
      last_ingested_at: null,
      quality: null,
      quality_checked_at: null,
      content_hash: null,
      up_to_date: false,
    },
  ],
}

const REPORT = {
  symbol: 'FAKEA',
  provider: 'yfinance',
  calendar: 'XNYS',
  checked_at: '2026-12-18T22:00:00Z',
  status: 'warn',
  bars: 4268,
  first_date: '2010-01-04',
  last_date: '2026-12-17',
  content_hash: 'a'.repeat(64),
  checks: [
    { name: 'stale_prices', label: 'Stale prices', status: 'warn', count: 1, message: '1 run(s) of 3+ identical closes.', examples: ['2011-04-14 to 2011-04-18 (3)'] },
    { name: 'duplicate_dates', label: 'Duplicate dates', status: 'ok', count: 0, message: 'One bar per session.', examples: [] },
  ],
}

const JOB = {
  id: 'job1',
  kind: 'data_refresh',
  lane: 'data',
  title: 'Data refresh: core_etf_us v1',
  state: 'succeeded',
  progress: 1,
  created_at: '2026-12-18T22:00:00Z',
  started_at: '2026-12-18T22:00:00Z',
  finished_at: '2026-12-18T22:00:05Z',
  cancel_requested: false,
  events: [{ id: 1, type: 'log', at: '2026-12-18T22:00:01Z', level: 'info', message: 'FAKEA: 1 new bar(s), incremental' }],
  result: { failed: [] },
  error: null,
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

type FetchFn = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>
let fetchMock: ReturnType<typeof vi.fn<FetchFn>>

beforeEach(() => {
  sessionStorage.clear()
  fetchMock = vi.fn<FetchFn>(async (input, init) => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    if (url.startsWith('/api/v1/health')) return json({ status: 'ok', app_version: '0', python_version: '3.12', git_commit: null, paper_only: true, latest_session: null })
    if (url === '/api/v1/universes' && method === 'GET') return json(UNIVERSES)
    if (url === '/api/v1/universes' && method === 'POST') {
      return json(
        { type: 'about:blank', title: 'Validation failed', status: 422, errors: [{ loc: ['body', 'symbols'], msg: "Value error, invalid symbol '../X'", type: 'value_error' }] },
        422,
      )
    }
    if (url.startsWith('/api/v1/data/symbols')) return json(COVERAGE)
    if (url.startsWith('/api/v1/data/quality/FAKEA')) return json(REPORT)
    if (url === '/api/v1/data/refresh') return json({ job_id: 'job1', state: 'queued' }, 202)
    if (url.startsWith('/api/v1/jobs/job1')) return json(JOB)
    return json({ title: 'Not Found', status: 404 }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

function renderData() {
  const router = createMemoryRouter(routes, { initialEntries: ['/data'] })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <AppProviders client={client}>
      <RouterProvider router={router} />
    </AppProviders>,
  )
}

describe('Data page', () => {
  it('shows coverage for the selected universe, ingested or not', async () => {
    renderData()
    const table = await screen.findByRole('table', { name: 'Symbol coverage' })
    const rows = within(table).getAllByRole('row')
    expect(rows).toHaveLength(3)
    expect(within(rows[1]!).getByText('FAKEA')).toBeInTheDocument()
    expect(within(rows[1]!).getByText('2010-01-04')).toBeInTheDocument()
    expect(within(rows[1]!).getByText('17.0 y')).toBeInTheDocument()
    expect(within(rows[1]!).getByText('Warn')).toBeInTheDocument()
    expect(within(rows[2]!).getByText('Not ingested')).toBeInTheDocument()
    expect(screen.getByText(/Latest session in store: 2026-12-17/)).toBeInTheDocument()
  })

  it('opens the quality drill-down with every check and its examples', async () => {
    const user = userEvent.setup()
    renderData()
    await user.click(await screen.findByRole('button', { name: 'FAKEA' }))
    expect(await screen.findByText('Stale prices')).toBeInTheDocument()
    expect(screen.getByText('2011-04-14 to 2011-04-18 (3)')).toBeInTheDocument()
    expect(screen.getByText('Duplicate dates')).toBeInTheDocument()
  })

  it('starts a refresh job and shows its progress log', async () => {
    const user = userEvent.setup()
    renderData()
    await user.click(await screen.findByRole('button', { name: /Refresh universe/ }))
    const panel = await screen.findByLabelText('Job Data refresh: core_etf_us v1')
    expect(within(panel).getByText('Data refresh: core_etf_us v1')).toBeInTheDocument()
    expect(within(panel).getByText('FAKEA: 1 new bar(s), incremental')).toBeInTheDocument()
    const refreshCall = fetchMock.mock.calls.find(([url]) => String(url) === '/api/v1/data/refresh')
    expect(JSON.parse(String(refreshCall?.[1]?.body))).toEqual({ universe: 'core_etf_us' })
    expect(sessionStorage.getItem('shadowdesk.data.activeJob')).toBe('job1')
  })

  it('maps API validation errors onto the universe form fields', async () => {
    const user = userEvent.setup()
    renderData()
    await user.click(await screen.findByRole('button', { name: /New universe/ }))
    await user.type(screen.getByLabelText('Name'), 'bad_one')
    await user.type(screen.getByLabelText('Symbols'), '../X')
    await user.click(screen.getByRole('button', { name: 'Save version' }))
    expect(await screen.findByText("invalid symbol '../X'")).toBeInTheDocument()
  })

  it('warns about survivorship bias on stock universes', async () => {
    const user = userEvent.setup()
    renderData()
    await screen.findByRole('table', { name: 'Symbol coverage' })
    await user.click(screen.getByRole('combobox', { name: 'Universe' }))
    await user.click(await screen.findByRole('option', { name: /megacap_us/ }))
    await waitFor(() => expect(screen.getByText('Survivorship bias')).toBeInTheDocument())
  })
})
