import { QueryClient } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { EquityPointOut, PaperAccountOut } from '@/api/generated/model'
import { AppProviders } from '@/AppProviders'
import { routes } from '@/routes'

// jsdom has no canvas.
vi.mock('@/components/charts/EChart', () => ({ EChart: ({ label }: { label: string }) => <div role="img" aria-label={label} /> }))

// Synthetic FAKE accounts.
const account = (id: string, name: string, state: PaperAccountOut['state'] = 'active') =>
  ({ id, name, state, inception_date: '2024-03-26' }) as PaperAccountOut

const assumptions = {
  engine: 'reference',
  price_basis: 'raw_with_actions',
  fill_timing: 'next_open',
  fill_timing_label: 'Next open',
  commission: 'none',
  slippage: '5 bps',
  trial_count: 3,
  research_family: 'sma_cross:FAKE',
}

const point = (session: string, daily_pnl: number, backfilled = false): EquityPointOut => ({
  session,
  daily_pnl,
  daily_return: daily_pnl / 100_000,
  equity: 100_000,
  cash: 0,
  revision: 1,
  backfilled,
})

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

/** A page of FAKE ledger entries; the memo carries the account and the entry number. */
const ledgerPage = (url: string) => {
  const [, id, query] = /paper-accounts\/([^/]+)\/ledger\?(.*)$/.exec(url)!
  const params = new URLSearchParams(query)
  const offset = Number(params.get('offset'))
  const count = Math.max(0, Math.min(Number(params.get('limit')), ledgerTotal - offset))
  const entries = Array.from({ length: count }, (_, i) => ({
    entry_id: offset + i + 1,
    session: '2024-03-27',
    memo: `${id} buy FAKE ${offset + i + 1}`,
    postings: [
      { account: 'positions:FAKE', debit: 100, credit: 0 },
      { account: 'cash', debit: 0, credit: 100 },
    ],
  }))
  return { total: ledgerTotal, entries }
}

let ledgerTotal: number
let accounts: PaperAccountOut[]
let points: EquityPointOut[]

const answer = async (input: RequestInfo | URL) => {
  const url = String(input)
  if (url.endsWith('/equity')) return json({ points, assumptions })
  if (url.includes('/ledger?')) return json(ledgerPage(url))
  if (url.startsWith('/api/v1/sessions/')) return json({ date: url.slice(-10), accounts: [] })
  if (url.startsWith('/api/v1/paper-accounts')) return json(accounts)
  if (url.startsWith('/api/v1/jobs')) return json([])
  return json({ title: 'Not Found', status: 404 }, 404)
}

beforeEach(() => {
  ledgerTotal = 120
  accounts = [account('pa-1', 'Fake trend'), account('pa-2', 'Fake other', 'archived')]
  points = [point('2024-03-26', 50, true), point('2024-03-27', -125.5), point('2024-03-28', 10)]
  vi.stubGlobal('fetch', vi.fn(answer))
})

afterEach(() => vi.unstubAllGlobals())

function renderPage(path = '/journal') {
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  render(
    <AppProviders client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <RouterProvider router={router} />
    </AppProviders>,
  )
  return router
}

const chart = (name: string) => screen.findByRole('img', { name: `Daily P&L of ${name}` })
const previous = () => screen.getByRole('button', { name: 'Previous session' })
const next = () => screen.getByRole('button', { name: 'Next session' })
const previousPage = () => screen.getByRole('button', { name: 'Previous' })
const nextPage = () => screen.getByRole('button', { name: 'Next' })

describe('Journal page', () => {
  it('shows the first account with its assumptions and names backfilled sessions', async () => {
    renderPage()
    expect(await chart('Fake trend')).toBeInTheDocument()
    expect(screen.getByLabelText('Assumptions')).toHaveTextContent('#3 in sma_cross:FAKE')
    expect(screen.getByText(/backfilled \(computed after the fact\), 1 of 3 sessions/)).toBeInTheDocument()
    expect(screen.getByText('No session selected.')).toBeInTheDocument()
  })

  it('reads the account and date from the URL', async () => {
    renderPage('/journal?account=pa-2&date=2024-03-27')
    expect(await chart('Fake other')).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Account' })).toHaveTextContent('Fake other (archived)')
    expect(screen.getByText('2024-03-27 · P&L −125.50 · −0.13 % · revision 1 · live')).toBeInTheDocument()
  })

  it('writes the chosen account to the URL and drops the date', async () => {
    const user = userEvent.setup()
    const router = renderPage('/journal?account=pa-1&date=2024-03-27')
    await chart('Fake trend')
    await user.click(screen.getByRole('combobox', { name: 'Account' }))
    await user.click(await screen.findByRole('option', { name: 'Fake other (archived)' }))
    expect(await chart('Fake other')).toBeInTheDocument()
    expect(router.state.location.search).toBe('?account=pa-2')
  })

  it('ignores an unknown account and a date without a session', async () => {
    renderPage('/journal?account=nope&date=not-a-date')
    expect(await chart('Fake trend')).toBeInTheDocument()
    expect(screen.getByText('No session selected.')).toBeInTheDocument()
  })

  it('steps through sessions with previous and next', async () => {
    const user = userEvent.setup()
    const router = renderPage()
    await chart('Fake trend')
    await user.click(previous())
    expect(router.state.location.search).toBe('?account=pa-1&date=2024-03-28')
    expect(next()).toBeDisabled()
    await user.click(previous())
    await user.click(previous())
    expect(router.state.location.search).toBe('?account=pa-1&date=2024-03-26')
    expect(previous()).toBeDisabled()
    await user.click(next())
    await waitFor(() => expect(router.state.location.search).toBe('?account=pa-1&date=2024-03-27'))
  })

  it('opens the session panel once a session is picked', async () => {
    const user = userEvent.setup()
    renderPage()
    await chart('Fake trend')
    expect(screen.queryByRole('region', { name: /^Session / })).not.toBeInTheDocument()
    await user.click(previous())
    expect(await screen.findByRole('region', { name: 'Session 2024-03-28' })).toBeInTheDocument()
    expect(fetch).toHaveBeenCalledWith('/api/v1/sessions/2024-03-28', expect.anything())
  })

  it('refreshes the session once its recompute job ends', async () => {
    const user = userEvent.setup()
    const job = { id: 'job-1', kind: 'paper_session', title: 'Recompute Fake trend', state: 'succeeded', progress: 1, finished_at: '2024-03-29T00:00:00Z', events: [] }
    const entry = (revision: number) => ({
      revision,
      kind: 'recompute',
      backfilled: false,
      created_at: '2024-03-28T22:00:00Z',
      fills: [],
      orders: [],
      positions: [],
      equity: { equity: 100_000, cash: 0, gross_exposure: 0, net_exposure: 0 },
      metrics: {},
      bars: {},
      code_version: 'fake',
      snapshot_hash: 'fake',
    })
    let submitted = false
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.endsWith('/sessions/recompute')) {
          submitted = true
          return json({ job_id: job.id, state: 'queued' }, 202)
        }
        if (url.startsWith('/api/v1/jobs/')) return json(job)
        if (url.startsWith('/api/v1/jobs')) return json(submitted ? [job] : [])
        if (url === '/api/v1/sessions/2024-03-28') {
          const current = entry(submitted ? 2 : 1)
          const detail = { account_id: 'pa-1', entry: current, all_revisions: [current], diffs: [], data_changes: [], status: null }
          return json({ date: '2024-03-28', accounts: [detail] })
        }
        return answer(input)
      }),
    )
    renderPage('/journal?account=pa-1&date=2024-03-28')
    expect(await screen.findByText(/^Revision 1 · live/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Recompute' }))
    await user.click(screen.getByRole('button', { name: 'Create new revision' }))
    expect(await screen.findByLabelText('Job Recompute Fake trend')).toBeInTheDocument()
    expect(await screen.findByText(/^Revision 2 · live/)).toBeInTheDocument()
  })

  it('shows a loading state', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL) => (String(input).includes('paper-accounts') ? new Promise<Response>(() => {}) : answer(input))),
    )
    renderPage()
    expect(await screen.findByRole('heading', { level: 1, name: 'Journal' })).toBeInTheDocument()
    expect(document.querySelector('[data-slot="skeleton"]')).toBeInTheDocument()
  })

  it.each([
    ['Paper accounts could not be loaded', /paper-accounts(\?|$)/],
    ['The journal could not be loaded', /\/equity$/],
  ])('says "%s"', async (title, failing) => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => (failing.test(String(input)) ? json({ title: 'Boom', status: 500 }, 500) : answer(input))),
    )
    renderPage()
    expect(await screen.findByText(title)).toBeInTheDocument()
  })

  it('links to Paper accounts when there are none', async () => {
    accounts = []
    renderPage()
    expect(await screen.findByText('No paper accounts yet')).toBeInTheDocument()
  })

  it('says when an account has no sessions', async () => {
    points = []
    renderPage()
    expect(await screen.findByText('No recorded sessions')).toBeInTheDocument()
  })

  it('switches between the calendar and the ledger, keeping the account and date', async () => {
    const user = userEvent.setup()
    const router = renderPage('/journal?account=pa-1&date=2024-03-27')
    await chart('Fake trend')
    expect(screen.getByRole('tab', { name: 'Calendar' })).toHaveAttribute('aria-selected', 'true')
    await user.click(screen.getByRole('tab', { name: 'Ledger' }))
    expect(await screen.findByRole('table', { name: 'Ledger' })).toHaveTextContent('pa-1 buy FAKE 1')
    expect(screen.getByLabelText('Assumptions')).toHaveTextContent('#3 in sma_cross:FAKE')
    expect(screen.getByText(/^120 journal entries/)).toBeInTheDocument()
    expect(router.state.location.search).toBe('?account=pa-1&date=2024-03-27&tab=ledger')
    await user.click(screen.getByRole('tab', { name: 'Calendar' }))
    expect(await chart('Fake trend')).toBeInTheDocument()
    expect(router.state.location.search).toBe('?account=pa-1&date=2024-03-27')
  })

  it('pages the ledger by entry', async () => {
    const user = userEvent.setup()
    renderPage('/journal?tab=ledger')
    expect(await screen.findByText('Page 1 of 3')).toBeInTheDocument()
    expect(previousPage()).toBeDisabled()
    await user.click(nextPage())
    expect(await screen.findByText('pa-1 buy FAKE 51')).toBeInTheDocument()
    await user.click(nextPage())
    expect(await screen.findByText('pa-1 buy FAKE 101')).toBeInTheDocument()
    expect(screen.getByText('Page 3 of 3')).toBeInTheDocument()
    expect(nextPage()).toBeDisabled()
    expect(fetch).toHaveBeenCalledWith('/api/v1/paper-accounts/pa-1/ledger?limit=50&offset=100', expect.anything())
  })

  it('starts the ledger at page one when the account changes', async () => {
    const user = userEvent.setup()
    const router = renderPage('/journal?account=pa-1&tab=ledger')
    await screen.findByText('Page 1 of 3')
    await user.click(nextPage())
    await screen.findByText('pa-1 buy FAKE 51')
    await user.click(screen.getByRole('combobox', { name: 'Account' }))
    await user.click(await screen.findByRole('option', { name: 'Fake other (archived)' }))
    expect(await screen.findByText('pa-2 buy FAKE 1')).toBeInTheDocument()
    expect(screen.getByText('Page 1 of 3')).toBeInTheDocument()
    expect(router.state.location.search).toBe('?account=pa-2&tab=ledger')
    expect(fetch).not.toHaveBeenCalledWith('/api/v1/paper-accounts/pa-2/ledger?limit=50&offset=50', expect.anything())
  })

  it('says why a ledger can be empty', async () => {
    ledgerTotal = 0
    renderPage('/journal?tab=ledger')
    expect(await screen.findByText('No ledger lines')).toBeInTheDocument()
    expect(screen.getByText(/opening capital deposit is not journaled.*older versions/)).toBeInTheDocument()
  })

  it.each([/\/ledger\?/, /\/equity$/])('says the ledger could not be loaded when %s fails', async (failing) => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => (failing.test(String(input)) ? json({ title: 'Boom', status: 500 }, 500) : answer(input))),
    )
    renderPage('/journal?tab=ledger')
    expect(await screen.findByText('The ledger could not be loaded')).toBeInTheDocument()
  })
})
