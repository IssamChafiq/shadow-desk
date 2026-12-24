import { QueryClient } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AppProviders } from '@/AppProviders'
import { routes } from '@/routes'

vi.mock('@/components/charts/EChart', () => ({ EChart: ({ label }: { label: string }) => <div role="img" aria-label={label} /> }))

const A = 'r-20261219-120000-aaaaaa'
const B = 'r-20261219-120100-bbbbbb'
const assumptions = { engine: 'reference', price_basis: 'adjusted', fill_timing: 'next_open', fill_timing_label: 'next open', commission: 'c', slippage: 's', frictionless: false, rebalance_band: 0.02, fractional_shares: false, shorting: 'off', gross_cap: 1, risk_free: 'none', trial_count: 2, research_family: 'f' }
const summary = (run_id: string, strategy: string, sharpe: number, engine = 'reference') => ({ engine, run_id, created_at: '2026-12-19T12:00:00Z', strategy, universe: 'fake_universe v1', symbols: 2, first_session: '2016-01-04', last_session: '2023-12-29', price_basis: 'adjusted', fill_timing: 'next_open', frictionless: false, final_equity: 1, total_return: 0.1, cagr: 0.05, sharpe, max_drawdown: -0.2, trial_count: 1, research_family: `${strategy}:fake_universe`, warnings: 0, trials: { family: `${strategy}:fake_universe`, trial_count: 1, dsr: 0.6, expected_max_sharpe: 0.4, post_vault: false } })
const COMPARE = {
  runs: [
    { run_id: A, label: 'sma_cross · aaaaaa', strategy: 'sma_cross', first_session: '2016-01-04', last_session: '2023-12-29', assumptions, trials: { family: 'f', trial_count: 2, dsr: 0.6, expected_max_sharpe: 0.4, post_vault: false } },
    { run_id: B, label: 'buy_and_hold · bbbbbb', strategy: 'buy_and_hold', first_session: '2016-01-04', last_session: '2023-12-29', assumptions: { ...assumptions, engine: 'backtrader', price_basis: 'raw_with_actions' }, trials: { family: 'f', trial_count: 2, dsr: 0.6, expected_max_sharpe: 0.4, post_vault: false } },
  ],
  sessions: ['2016-01-04', '2016-01-05'],
  equity: [
    [1, 1.01],
    [1, 0.99],
  ],
  drawdown: [
    [0, 0],
    [0, -0.01],
  ],
  metrics: [
    { key: 'sharpe', direction: 'higher', values: [0.53, 0.6] },
    { key: 'max_drawdown', direction: 'higher', values: [-0.258, -0.34] },
    { key: 'beta', direction: 'neutral', values: [0.5, 1] },
  ],
  correlation: [
    [1, 0.4],
    [0.4, 1],
  ],
  differences: ['price basis differs: adjusted vs raw_with_actions'],
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
type FetchFn = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>
let fetchMock: ReturnType<typeof vi.fn<FetchFn>>
let compare: unknown

beforeEach(() => {
  compare = COMPARE
  fetchMock = vi.fn<FetchFn>(async (input) => {
    const url = String(input)
    if (url.startsWith('/api/v1/health')) return json({ status: 'ok', app_version: '0', python_version: '3.12', git_commit: null, paper_only: true, latest_session: null, worker_online: true, queued_jobs: 0, running_jobs: 0 })
    if (url === '/api/v1/strategies') return json([])
    if (url.startsWith('/api/v1/runs?')) return json({ total: 2, items: [summary(A, 'sma_cross', 0.53), summary(B, 'buy_and_hold', 0.6, 'backtrader')] })
    if (url === '/api/v1/runs/compare') return json(compare)
    if (url === '/api/v1/runs/defaults') return json({ engines: [{ name: 'reference', label: 'Reference' }, { name: 'backtrader', label: 'Backtrader' }] })
    return json({ title: 'Not Found', status: 404 }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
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

describe('Compare page', () => {
  it('asks for two runs, then compares the ticked ones', async () => {
    const user = userEvent.setup()
    const router = renderAt('/compare')
    expect(await screen.findByText('Select at least two runs')).toBeInTheDocument()
    await user.click(await screen.findByRole('checkbox', { name: `Select run ${A}` }))
    await user.click(screen.getByRole('checkbox', { name: `Select run ${B}` }))
    expect(router.state.location.search).toBe(`?runs=${A}%2C${B}`)
    const table = await screen.findByRole('table', { name: 'Metrics comparison' })
    const body = JSON.parse(String(fetchMock.mock.calls.find(([u]) => String(u) === '/api/v1/runs/compare')?.[1]?.body)) as { run_ids: string[] }
    expect(body.run_ids).toEqual([A, B])
    expect(within(table).getByText('sma_cross · aaaaaa')).toBeInTheDocument()
  })

  it('highlights the best value per row by direction and flags differing assumptions', async () => {
    renderAt(`/compare?runs=${A},${B}`)
    const table = await screen.findByRole('table', { name: 'Metrics comparison' })
    const rows = within(table).getAllByRole('row')
    const cells = (i: number) => within(rows[i]!).getAllByRole('cell')
    expect(cells(1)[2]).toHaveAttribute('data-best', 'true') // Sharpe 0.60
    expect(cells(1)[1]).not.toHaveAttribute('data-best')
    expect(cells(3)[1]).toHaveAttribute('data-best', 'true') // drawdown -25.8 % beats -34 %
    expect(cells(4)[1]).not.toHaveAttribute('data-best') // beta is neutral
    expect(screen.getByText('price basis differs: adjusted vs raw_with_actions')).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Correlation matrix' })).toBeInTheDocument()
  })

  it('puts each run its trial count and DSR under its Sharpe, and compares the DSRs', async () => {
    compare = { ...COMPARE, runs: [COMPARE.runs[0]!, { ...COMPARE.runs[1]!, trials: { ...COMPARE.runs[1]!.trials, trial_count: 7, dsr: 0.8 } }] }
    renderAt(`/compare?runs=${A},${B}`)
    const table = await screen.findByRole('table', { name: 'Metrics comparison' })
    const rows = within(table).getAllByRole('row')
    const sharpe = within(rows[1]!).getAllByRole('cell')
    expect(within(sharpe[1]!).getByText('2 trials · DSR 60 %')).toBeInTheDocument()
    expect(within(sharpe[2]!).getByText('7 trials · DSR 80 %').parentElement).toHaveAccessibleDescription(/trial #2 of its family/)
    const dsr = within(rows[2]!).getAllByRole('cell')
    expect(dsr[0]).toHaveTextContent('DSR(higher is better)')
    expect(dsr[2]).toHaveTextContent('80.0 %')
    expect(dsr[2]).toHaveAttribute('data-best', 'true')
    expect(dsr[1]).not.toHaveAttribute('data-best')
    expect(table).not.toHaveTextContent('· trial #')
  })

  it('shows a missing DSR as n/a and never marks it best', async () => {
    compare = { ...COMPARE, runs: [COMPARE.runs[0]!, { ...COMPARE.runs[1]!, trials: { ...COMPARE.runs[1]!.trials, dsr: null } }] }
    renderAt(`/compare?runs=${A},${B}`)
    const table = await screen.findByRole('table', { name: 'Metrics comparison' })
    const dsr = within(within(table).getAllByRole('row')[2]!).getAllByRole('cell')
    expect(dsr[2]).toHaveTextContent('n/a')
    expect(dsr[2]).not.toHaveAttribute('data-best')
    expect(dsr[1]).not.toHaveAttribute('data-best')
    expect(within(table).getByText('2 trials · DSR n/a')).toBeInTheDocument()
  })

  it('puts the trial count and DSR next to the Sharpe in the runs table', async () => {
    renderAt('/compare')
    const table = await screen.findByRole('table', { name: 'All runs' })
    const cell = (await within(table).findByText('0.53')).closest('td')!
    const note = within(cell).getByText('1 trial · DSR 60 %')
    expect(note.parentElement).toHaveAccessibleDescription(/trial #1 of its family/)
    expect(note.closest('a, button')).toBeNull()
    expect(within(table).queryByRole('columnheader', { name: 'Trial' })).not.toBeInTheDocument()
  })

  it('names the engine in the runs table only for runs from another engine', async () => {
    renderAt('/compare')
    const table = await screen.findByRole('table', { name: 'All runs' })
    expect(await within(table).findByText('Backtrader')).toBeInTheDocument()
    expect(within(table).queryByText(/reference/i)).not.toBeInTheDocument()
  })

  it('shows the engine in the header of each compared run', async () => {
    renderAt(`/compare?runs=${A},${B}`)
    const table = await screen.findByRole('table', { name: 'Metrics comparison' })
    const headers = within(table).getAllByRole('columnheader')
    expect(await within(headers[2]!).findByText('Backtrader engine')).toBeInTheDocument()
    expect(within(headers[1]!).getByText('Reference engine')).toBeInTheDocument()
  })
})
