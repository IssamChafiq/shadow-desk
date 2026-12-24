import { QueryClient } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AppProviders } from '@/AppProviders'
import { routes } from '@/routes'

// Synthetic fixtures (FAKE* symbols): never real market data.
const PAIRS = {
  id: 'pairs_coint',
  name: 'Cointegrated pairs',
  family: 'stat_arb',
  summary: 'Trade the spread of cointegrated pairs back to its mean.',
  rationale_md: 'Two prices tied by **economics** drift apart and return.\n\n- one\n- two',
  rules_md: 'Enter at `|z| > 2`.',
  references: [{ authors: 'Gatev, Goetzmann & Rouwenhorst', year: 2006, title: 'Pairs Trading', link: 'https://example.org/pairs' }],
  data_requirements: ['close'],
  default_universe: 'fake_pairs',
  can_short: true,
  failure_modes: ['The relationship breaks.'],
  params_schema: { properties: { entry_z: { default: 2, exclusiveMinimum: 0, maximum: 5, description: 'Entry |z|', title: 'Entry z', type: 'number' } }, type: 'object' },
  default_params: { entry_z: 2 },
  parity: [
    { engine: 'reference', status: 'exact', note: 'The reference engine.', trades: 0, datasets: 0 },
    { engine: 'backtrader', status: 'pending', note: 'Not tested yet.', trades: 0, datasets: 0 },
  ],
}
const TREND = { ...PAIRS, id: 'sma_cross', name: 'SMA cross', family: 'trend', can_short: false, summary: 'Fast above slow.' }
const OVERLAYS = [
  { id: 'stops', name: 'Stops', stage: 'sleeve', summary: 'Trailing ATR stop.', rationale_md: 'r', rules_md: 'r', references: [], path_dependent: true, params_schema: {}, default_params: {} },
]
const UNIVERSES = [
  { name: 'fake_pairs', version: 1, versions: [1], kind: 'pairs', description: '', symbols: ['FAKEA', 'FAKEB'], pairs: [['FAKEA', 'FAKEB']], selection_date: null, created: '2026-12-18', source: 'builtin', notes: '', survivorship_warning: null },
]
const SCREEN = {
  as_of: '2026-12-17',
  formation: 252,
  universe: 'fake_pairs',
  pairs: [
    { y: 'FAKEA', x: 'FAKEB', passed: false, reasons: ['p = 0.31 ≥ 0.05: not cointegrated'], pvalue: 0.31, tstat: -1.9, beta: 0.8, half_life: 40, zscore: 0.5, sessions: 252 },
  ],
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
type FetchFn = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>
let fetchMock: ReturnType<typeof vi.fn<FetchFn>>

beforeEach(() => {
  fetchMock = vi.fn<FetchFn>(async (input, init) => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    if (url.startsWith('/api/v1/health')) return json({ status: 'ok', app_version: '0', python_version: '3.12', git_commit: null, paper_only: true, latest_session: null, worker_online: true, queued_jobs: 0, running_jobs: 0 })
    if (url === '/api/v1/strategies') return json([TREND, PAIRS])
    if (url === '/api/v1/strategies/pairs_coint') return json(PAIRS)
    if (url === '/api/v1/overlays') return json(OVERLAYS)
    if (url === '/api/v1/universes') return json(UNIVERSES)
    if (url === '/api/v1/runs/defaults') return json({ engines: [{ name: 'reference', label: 'Reference' }, { name: 'backtrader', label: 'Backtrader' }] })
    if (url === '/api/v1/strategies/pairs_coint/screen' && method === 'POST') return json(SCREEN)
    if (url.startsWith('/api/v1/runs?')) {
      return json({
        total: 1,
        items: [{ run_id: 'r-20261219-120000-abcdef', created_at: '2026-12-19T12:00:00Z', strategy: 'stack', sleeves: ['pairs_coint', 'sma_cross'], overlays: [], universe: null, symbols: 2, first_session: '2016-01-04', last_session: '2023-12-29', price_basis: 'adjusted', fill_timing: 'next_open', frictionless: false, final_equity: 1, total_return: 0, cagr: 0, sharpe: 0.42, max_drawdown: 0, trial_count: 2, research_family: 'stack:pairs_coint+sma_cross', warnings: 0, trials: { family: 'stack:pairs_coint+sma_cross', trial_count: 2, dsr: 0.6, expected_max_sharpe: 0.4, post_vault: false } }],
      })
    }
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

describe('Strategies pages', () => {
  it('lists strategies by family, then the overlays', async () => {
    const user = userEvent.setup()
    renderAt('/strategies')
    const trend = await screen.findByRole('region', { name: 'Trend' })
    expect(within(trend).getByText('SMA cross')).toBeInTheDocument()
    const statArb = screen.getByRole('region', { name: 'Statistical arbitrage' })
    expect(within(statArb).getByText('can short')).toBeInTheDocument()
    const overlays = screen.getByRole('region', { name: 'Overlays' })
    expect(within(overlays).getByText('path-dependent')).toBeInTheDocument()
    await user.click(within(statArb).getByRole('link'))
    expect(await screen.findByRole('heading', { name: 'Cointegrated pairs' })).toBeInTheDocument()
  })

  it('shows rationale, rules, parameters, parity and runs, and screens pairs', async () => {
    const user = userEvent.setup()
    renderAt('/strategies/pairs_coint')
    expect(await screen.findByText('economics')).toBeInTheDocument()
    expect(screen.getByText('|z| > 2')).toBeInTheDocument()
    expect(screen.getByText('Entry |z|')).toBeInTheDocument()
    expect(screen.getByText('>0 – 5')).toBeInTheDocument()
    expect(screen.getByText('The relationship breaks.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Pairs Trading' })).toHaveAttribute('href', 'https://example.org/pairs')
    expect(screen.getByText('Same trades as the reference engine on three test markets.')).toBeInTheDocument()
    const parity = screen.getByRole('table', { name: 'Engine parity' })
    const reference = await within(parity).findByRole('row', { name: /^Reference exact/ })
    expect(within(reference).getAllByRole('cell')[2]).toHaveTextContent('The reference engine.')
    expect(within(parity).getByRole('row', { name: /^Backtrader not tested/ })).toHaveTextContent('Not tested yet.')
    expect(parity).not.toHaveTextContent('0')
    const runs = await screen.findByRole('table', { name: 'Runs that use it' })
    expect(within(runs).getByText('sleeve of pairs_coint + sma_cross')).toBeInTheDocument()
    const sharpe = within(runs).getByText('0.42').closest('td')!
    expect(within(sharpe).getByText('2 trials · DSR 60 %').parentElement).toHaveAccessibleDescription(/trial #2 of its family/)
    expect(within(runs).getByText('stack:pairs_coint+sma_cross')).toBeInTheDocument()
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('uses=pairs_coint'))).toBe(true)

    await user.click(screen.getByRole('button', { name: /Screen/ }))
    const result = await screen.findByRole('table', { name: 'Pairs screen result' })
    expect(within(result).getByText('fails')).toBeInTheDocument()
    expect(within(result).getByText('p = 0.31 ≥ 0.05: not cointegrated')).toBeInTheDocument()
    const call = fetchMock.mock.calls.find(([url]) => String(url).endsWith('/screen'))
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ universe: 'fake_pairs' })
  })

  it('has a designed unknown-strategy state', async () => {
    renderAt('/strategies/nope')
    expect(await screen.findByText('Unknown strategy')).toBeInTheDocument()
  })
})
