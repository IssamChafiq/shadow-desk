import { QueryClient } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AppProviders } from '@/AppProviders'
import { routes } from '@/routes'

// jsdom has no canvas: charts render as labelled placeholders here; their builders are unit-tested.
vi.mock('@/components/charts/EChart', () => ({ EChart: ({ label }: { label: string }) => <div role="img" aria-label={label} /> }))
vi.mock('@/components/charts/PriceChart', () => ({ PriceChart: ({ chart }: { chart: { symbol: string } }) => <div role="img" aria-label={`${chart.symbol} price chart`} /> }))

const ID = 'r-20261219-120000-abcdef'
const metrics = { total_return: 0.42, cagr: 0.0552, volatility: 0.12, sharpe: 0.53, sortino: 0.7, max_drawdown: -0.258, calmar: 0.21, psr: 0.97, turnover: 1.5, hit_rate: 0.55, trades: 38 }
// Synthetic fixture (FAKE* symbols): never real market data.
const RUN = {
  run_id: ID,
  status: 'completed',
  created_at: '2026-12-19T12:00:00Z',
  duration_s: 2.4,
  app_version: '0.1.0',
  config: { strategy: 'sma_cross', params: { fast: 50, slow: 200 }, universe: 'fake_universe', universe_version: 1, symbols: null, start: '2016-01-04', end: '2023-12-29', initial_capital: 100000, price_basis: 'adjusted', execution: { fill_timing: 'next_open', commission_bps: 5 }, benchmark: 'FAKEB', seed: 0, engine: 'reference', acknowledged_quality_errors: [] },
  config_hash: 'c'.repeat(64),
  data_snapshot_hash: 'd'.repeat(64),
  universe: { name: 'fake_universe', version: 1 },
  symbols: ['FAKEA', 'FAKEB'],
  excluded: [{ symbol: 'FAKEC', reason: 'data-quality errors: non_positive_prices' }],
  first_session: '2016-01-04',
  last_session: '2023-12-29',
  sessions: 2012,
  warmup_sessions: 200,
  initial_capital: 100000,
  final_equity: 142000,
  assumptions: { engine: 'reference', price_basis: 'adjusted', fill_timing: 'next_open', fill_timing_label: 'next open', commission: 'max(1, 5 bps x notional)', slippage: '2 bps half spread', frictionless: false, rebalance_band: 0.02, fractional_shares: false, shorting: 'off', gross_cap: 1, risk_free: 'none (0%)', trial_count: 3, research_family: 'sma_cross:fake_universe' },
  trials: { family: 'sma_cross:fake_universe', trial_count: 3, dsr: 0.6, expected_max_sharpe: 0.4, post_vault: false },
  metrics,
  benchmark: { symbol: 'FAKEB', strategy: 'buy_and_hold', final_equity: 120000, metrics: { ...metrics, cagr: 0.03, sharpe: 0.3 } },
  costs: { commissions: 120.5, slippage: 40.25, borrow: 0, dividends: 0, interest: 0 },
  ledger_entries: 120,
  warnings: ['HYGX: first price after the start'],
  metric_definitions: { sharpe: 'Mean daily excess return / its standard deviation x sqrt(252).' },
  data_changed: false,
}
const STACK_ID = 'r-20261219-130000-abcdef'
const STACK_RUN = {
  ...RUN,
  run_id: STACK_ID,
  universe: null,
  config: {
    ...RUN.config,
    strategy: 'stack',
    params: {},
    universe: null,
    universe_version: null,
    sleeves: [
      { strategy: 'sma_cross', params: { fast: 50, slow: 200 }, universe: 'fake_universe', universe_version: 1, symbols: null },
      { strategy: 'buy_and_hold', params: {}, universe: null, universe_version: null, symbols: ['FAKEA'] },
    ],
    overlays: [{ id: 'vol_target', params: { target_vol: 0.1, max_leverage: 2 } }],
    execution: { ...RUN.config.execution, gross_cap: 2 },
  },
  assumptions: { ...RUN.assumptions, gross_cap: 2, margin: 'up to 100% of equity borrowed at the cash rate + 100 bps/yr', research_family: 'stack:buy_and_hold+sma_cross' },
  trials: { family: 'stack:buy_and_hold+sma_cross', trial_count: 1, dsr: 0.6, expected_max_sharpe: 0.4, post_vault: false },
}

const NO_DSR_ID = 'r-20261219-150000-abcdef'
const NO_DSR_RUN = { ...RUN, run_id: NO_DSR_ID, trials: { ...RUN.trials, dsr: null, expected_max_sharpe: null } }
const BACKTRADER_ID = 'r-20261219-140000-abcdef'
const BACKTRADER_RUN = { ...RUN, run_id: BACKTRADER_ID, assumptions: { ...RUN.assumptions, engine: 'backtrader' } }
const ENGINES = [
  { name: 'reference', label: 'Reference' },
  { name: 'backtrader', label: 'Backtrader' },
]

const TRADES = [
  { session: '2016-01-05', decided_on: '2016-01-04', symbol: 'FAKEA', side: 'buy', quantity: 100, reference_price: 50, fill_price: 50.01, commission: 2.5, slippage_cost: 1, reason: 'SMA(50) 49.1 > SMA(200) 47.2: long 50%' },
]

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
type FetchFn = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>
let fetchMock: ReturnType<typeof vi.fn<FetchFn>>

beforeEach(() => {
  fetchMock = vi.fn<FetchFn>(async (input, init) => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    if (url.startsWith('/api/v1/health')) return json({ status: 'ok', app_version: '0', python_version: '3.12', git_commit: null, paper_only: true, latest_session: null, worker_online: true, queued_jobs: 0, running_jobs: 0 })
    if (url === `/api/v1/runs/${ID}`) return json(RUN)
    if (url === `/api/v1/runs/${STACK_ID}`) return json(STACK_RUN)
    if (url === `/api/v1/runs/${NO_DSR_ID}`) return json(NO_DSR_RUN)
    if (url === `/api/v1/runs/${BACKTRADER_ID}`) return json(BACKTRADER_RUN)
    if (url === '/api/v1/runs/defaults') return json({ engines: ENGINES })
    if (url === `/api/v1/runs/${STACK_ID}/stack`)
      return json({
        sessions: ['2016-01-04', '2016-01-05'],
        series: { 'sleeve.sma_cross.gross': [0.3, 0.4], 'sleeve.buy_and_hold.gross': [0.5, 0.5], 'vol_target.scale': [1.2, 1.4], 'stack.gross': [0.8, 0.9] },
      })
    if (url === `/api/v1/runs/${ID}/equity`) return json({ sessions: ['2016-01-04'], equity: [100000], cash: [100000], gross_exposure: [0], net_exposure: [0], benchmark_equity: [100000] })
    if (url === `/api/v1/runs/${ID}/drawdown`) return json({ sessions: ['2016-01-04'], drawdown: [0], benchmark_drawdown: [0] })
    if (url === `/api/v1/runs/${ID}/analytics`) return json({ sessions: ['2016-01-04'], monthly: [{ year: 2016, month: 1, value: 0, sessions: 1 }], yearly: [{ year: 2016, month: null, value: 0, sessions: 1 }], rolling_window: 252, rolling_sharpe: [null], rolling_volatility: [null], gross_exposure: [0], net_exposure: [0], cumulative_costs: [0], cost_share_of_initial: [0], cost_annual_bps: 12.5 })
    if (url.startsWith(`/api/v1/runs/${ID}/trades`)) return json(TRADES)
    if (url.startsWith(`/api/v1/runs/${ID}/symbols/FAKEA`)) return json({ symbol: 'FAKEA', price_basis: 'adjusted', candles: [], trades: [], indicators: [{ name: 'sma_fast', pane: 'price', values: [] }], weights: [], data_changed: false })
    if (url === '/api/v1/runs' && method === 'POST') return json({ job_id: 'job7', state: 'queued' }, 202)
    if (url.startsWith('/api/v1/jobs/job7')) return json({ id: 'job7', kind: 'backtest', lane: 'backtest', title: 'Backtest sma_cross on fake_universe v1', state: 'queued', progress: 0, created_at: '2026-12-19T12:00:00Z', started_at: null, finished_at: null, cancel_requested: false, events: [], result: null, error: null })
    return json({ title: 'Not Found', status: 404 }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
  vi.stubGlobal('EventSource', undefined)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

function renderAt(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <AppProviders client={client}>
      <RouterProvider router={router} />
    </AppProviders>,
  )
  return router
}

describe('Run detail page', () => {
  it('states the assumptions and headline metrics with units', async () => {
    renderAt(`/runs/${ID}`)
    expect(await screen.findByRole('heading', { name: 'sma_cross on fake_universe v1' })).toBeInTheDocument()
    const assumptions = screen.getByLabelText('Assumptions')
    expect(await within(assumptions).findByText('Reference')).toBeInTheDocument()
    expect(within(assumptions).getByText('Adjusted prices')).toBeInTheDocument()
    expect(within(assumptions).getByText('next open')).toBeInTheDocument()
    expect(within(assumptions).getByText('#3 in sma_cross:fake_universe')).toBeInTheDocument()
    const strip = screen.getByLabelText('Metrics')
    expect(within(strip).getByText('+5.52 %')).toBeInTheDocument()
    expect(within(strip).getByText('-25.80 %')).toBeInTheDocument()
    const note = within(strip).getByText('3 trials · DSR 60 %')
    expect(note.parentElement).toHaveAccessibleDescription(/trial #3 of its family/)
    expect(within(strip).getByText('60.0 %')).toBeInTheDocument()
    expect(within(strip).queryByText(/in family/)).not.toBeInTheDocument()
    expect(within(strip).getByText('FAKEB +3.00 %')).toBeInTheDocument()
    expect(screen.getByText('1 warning(s), 1 symbol(s) excluded')).toBeInTheDocument()
    expect(await screen.findByRole('img', { name: 'Equity curve against the benchmark' })).toBeInTheDocument()
    expect(await screen.findByText(/12\.5 bps of equity per year/)).toBeInTheDocument()
  })

  it('puts the trial count and DSR under the rolling Sharpe chart', async () => {
    renderAt(`/runs/${ID}`)
    const chart = await screen.findByRole('img', { name: 'Rolling Sharpe ratio and volatility' })
    const note = within(chart.parentElement!).getByText('3 trials · DSR 60 %')
    expect(note.parentElement).toHaveAccessibleDescription(/trial #3 of its family/)
  })

  it('says n/a for a run without a DSR', async () => {
    renderAt(`/runs/${NO_DSR_ID}`)
    const strip = await screen.findByLabelText('Metrics')
    expect(within(strip).getByText('3 trials · DSR n/a')).toBeInTheDocument()
    expect(within(strip).getByText('n/a')).toBeInTheDocument()
  })

  it('explains the DSR with its formula', async () => {
    const user = userEvent.setup()
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    )
    renderAt(`/runs/${ID}`)
    const strip = await screen.findByLabelText('Metrics')
    await user.hover(within(strip).getByText('DSR'))
    expect(await screen.findByRole('tooltip')).toHaveTextContent('SR0 = √V × ((1 − γ) × Φ⁻¹(1 − 1/N)')
  })

  it('names the engine by its label, not its id', async () => {
    renderAt(`/runs/${BACKTRADER_ID}`)
    const assumptions = await screen.findByLabelText('Assumptions')
    expect(await within(assumptions).findByText('Backtrader')).toBeInTheDocument()
    expect(within(assumptions).queryByText('backtrader')).not.toBeInTheDocument()
  })

  it('lists trades with their reasons and shows the price chart', async () => {
    const user = userEvent.setup()
    renderAt(`/runs/${ID}`)
    await user.click(await screen.findByRole('tab', { name: 'Trades' }))
    const table = await screen.findByRole('table', { name: 'Trades' })
    expect(within(table).getByText('SMA(50) 49.1 > SMA(200) 47.2: long 50%')).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: 'Price & trades' }))
    expect(await screen.findByRole('img', { name: 'FAKEA price chart' })).toBeInTheDocument()
    expect(screen.getByText(/indicators: sma_fast/)).toBeInTheDocument()
  })

  it('re-runs the frozen config and clones it to the Lab', async () => {
    const user = userEvent.setup()
    const router = renderAt(`/runs/${ID}`)
    await user.click(await screen.findByRole('tab', { name: 'Config' }))
    await user.click(screen.getByRole('button', { name: /Re-run/ }))
    expect(await screen.findByLabelText(/Job Backtest sma_cross/)).toBeInTheDocument()
    const call = fetchMock.mock.calls.find(([url, init]) => String(url) === '/api/v1/runs' && init?.method === 'POST')
    const body = JSON.parse(String(call?.[1]?.body)) as Record<string, unknown>
    expect(body).toMatchObject({ strategy: 'sma_cross', universe: 'fake_universe', universe_version: 1, params: { fast: 50, slow: 200 } })
    expect(body).not.toHaveProperty('engine')
    expect(screen.getByRole('button', { name: /Promote to paper/ })).toBeEnabled()
    expect(screen.getByRole('link', { name: /Clone to Lab/ })).toHaveAttribute('href', `/lab?from=${ID}`)
    await user.click(screen.getByRole('button', { name: /Clone to Lab/ }))
    await waitFor(() => expect(router.state.location.pathname + router.state.location.search).toBe(`/lab?from=${ID}`))
  })

  it('opens the robustness tab, fetching studies only then, and links to a sweep', async () => {
    const user = userEvent.setup()
    const base = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation(async (input, init) => (String(input).startsWith('/api/v1/validation/studies') ? json([]) : base(input, init)))
    renderAt(`/runs/${ID}`)
    expect(await screen.findByRole('link', { name: /Sweep this run/ })).toHaveAttribute('href', `/sweeps?run=${ID}`)
    const asked = () => fetchMock.mock.calls.some(([url]) => String(url).startsWith('/api/v1/validation/studies'))
    expect(asked()).toBe(false)
    await user.click(screen.getByRole('tab', { name: 'Robustness' }))
    expect(await screen.findByRole('button', { name: 'Compute robustness' })).toBeInTheDocument()
    expect(asked()).toBe(true)
  })

  it('has a designed not-found state', async () => {
    renderAt('/runs/r-20240101-000000-000000')
    expect(await screen.findByText('Run not found')).toBeInTheDocument()
  })

  it('shows how a stack built its book', async () => {
    const user = userEvent.setup()
    renderAt(`/runs/${STACK_ID}`)
    expect(await screen.findByRole('heading', { name: 'stack of sma_cross + buy_and_hold' })).toBeInTheDocument()
    expect(within(screen.getByLabelText('Assumptions')).getByText(/gross cap 2x, margin up to 100%/)).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: 'Stack' }))
    expect(await screen.findByRole('img', { name: 'Stacked gross exposure by sleeve' })).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Overlay scales and regime states over time' })).toBeInTheDocument()
    expect(screen.getByText('sma_cross on fake_universe v1 · buy_and_hold on FAKEA')).toBeInTheDocument()
    expect(screen.getByText('vol_target')).toBeInTheDocument()
    expect(screen.getByText(/× 1\.40/)).toBeInTheDocument()
  })

  it('has no Stack tab for a plain run', async () => {
    renderAt(`/runs/${ID}`)
    await screen.findByRole('tab', { name: 'Config' })
    expect(screen.queryByRole('tab', { name: 'Stack' })).not.toBeInTheDocument()
  })
})
