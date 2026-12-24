import { QueryClient } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { VaultOut } from '@/api/generated/model'
import { AppProviders } from '@/AppProviders'
import { presetRange } from '@/features/lab/labForm'
import { routes } from '@/routes'

// Synthetic fixtures (FAKE* symbols): never real market data.
const STRATEGIES = [
  {
    id: 'sma_cross',
    name: 'SMA cross',
    family: 'trend',
    summary: 'Long when the fast average is above the slow one.',
    rationale_md: 'Trends persist.\n\nSecond paragraph.',
    references: [{ authors: 'Brock et al.', year: 1992, title: 'Simple technical trading rules', link: null }],
    data_requirements: ['close'],
    default_universe: 'fake_universe',
    can_short: false,
    params_schema: {
      properties: {
        fast: { default: 50, description: 'Fast average (sessions)', maximum: 250, minimum: 2, title: 'Fast', type: 'integer' },
        slow: { default: 200, description: 'Slow average (sessions)', maximum: 500, minimum: 3, title: 'Slow', type: 'integer' },
      },
      type: 'object',
    },
    default_params: { fast: 50, slow: 200 },
  },
  {
    id: 'buy_and_hold',
    name: 'Buy and hold',
    family: 'allocation',
    summary: 'Equal weight, held.',
    rationale_md: 'Markets go up.',
    references: [],
    data_requirements: ['close'],
    default_universe: 'fake_universe',
    can_short: false,
    params_schema: { properties: {}, type: 'object' },
    default_params: {},
  },
]

function parityOf(engine: string, statuses: Record<string, string>) {
  return Object.fromEntries(Object.entries(statuses).map(([id, status]) => [id, { engine, status, note: `${engine} on ${id}.`, trades: 1, datasets: 1 }]))
}

const DEFAULTS = {
  execution_schema: {
    $defs: { FillTiming: { enum: ['next_open', 'same_close'], title: 'FillTiming', type: 'string' } },
    properties: {
      fill_timing: { $ref: '#/$defs/FillTiming', default: 'next_open', title: 'Fill timing' },
      commission_bps: { default: 5, minimum: 0, maximum: 500, title: 'Commission (bps)', type: 'number' },
      commission_min: { default: 1, minimum: 0, title: 'Minimum commission', type: 'number' },
      half_spread_bps: { default: 2, minimum: 0, maximum: 500, title: 'Half spread (bps)', type: 'number' },
      impact_k: { default: 0, minimum: 0, maximum: 10, title: 'Market impact k', type: 'number' },
      allow_short: { default: false, title: 'Allow shorting', type: 'boolean' },
    },
    type: 'object',
  },
  execution: { fill_timing: 'next_open', commission_bps: 5, commission_min: 1, half_spread_bps: 2, impact_k: 0, allow_short: false },
  initial_capital: 100000,
  benchmark: 'FAKEB',
  engines: [
    { name: 'reference', label: 'Reference', available: true, note: null, limits: [], parity: parityOf('reference', { sma_cross: 'exact', buy_and_hold: 'exact', stack: 'exact' }) },
    {
      name: 'backtrader',
      label: 'Backtrader',
      available: true,
      note: null,
      limits: ['Adjusted prices only', 'Whole shares only'],
      parity: parityOf('backtrader', { sma_cross: 'exact', buy_and_hold: 'approximate', stack: 'pending' }),
    },
    { name: 'nautilus', label: 'NautilusTrader', available: false, note: 'Not installed: run just setup', limits: [], parity: {} },
  ],
}

const UNIVERSES = [
  { name: 'fake_universe', version: 1, versions: [1], kind: 'etf', description: '', symbols: ['FAKEA', 'FAKEB'], pairs: [], selection_date: null, created: '2026-12-18', source: 'builtin', notes: '', survivorship_warning: null },
]

const OVERLAYS = [
  {
    id: 'regime_gate',
    name: 'Regime gate',
    stage: 'sleeve',
    summary: 'Trend sleeves in trends, mean reversion in ranges.',
    rationale_md: 'r',
    rules_md: 'r',
    references: [],
    path_dependent: false,
    params_schema: { properties: { adx_window: { default: 14, minimum: 2, maximum: 100, title: 'ADX window', type: 'integer' } }, type: 'object' },
    default_params: { adx_window: 14 },
  },
  {
    id: 'vol_target',
    name: 'Volatility target',
    stage: 'portfolio',
    summary: 'Scale the book to a target volatility.',
    rationale_md: 'r',
    rules_md: 'r',
    references: [],
    path_dependent: false,
    params_schema: {
      properties: {
        target_vol: { default: 0.1, exclusiveMinimum: 0, maximum: 1, title: 'Target vol', type: 'number' },
        max_leverage: { default: 2, minimum: 1, maximum: 2, title: 'Max leverage', type: 'number' },
      },
      type: 'object',
    },
    default_params: { target_vol: 0.1, max_leverage: 2 },
  },
]

const PRESETS = [
  {
    id: 'desk_stack',
    name: 'Desk Stack',
    summary: 'Sleeves, regime-gated, vol-targeted.',
    description_md: 'd',
    strategy: 'stack',
    sleeves: [
      { strategy: 'sma_cross', params: {}, universe: 'fake_universe', universe_version: null, symbols: null },
      { strategy: 'buy_and_hold', params: {}, universe: null, universe_version: null, symbols: ['FAKEA'] },
    ],
    overlays: [
      { id: 'regime_gate', params: {} },
      { id: 'vol_target', params: { target_vol: 0.1 } },
    ],
  },
]

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

type FetchFn = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>
let fetchMock: ReturnType<typeof vi.fn<FetchFn>>
let runResponse: () => Response
let vaultResponse: () => Response | Promise<Response>

/** A locked vault far in the past, so that it is out of the way unless a test moves it. */
const PAST_VAULT: VaultOut = { start: '1990-01-01', end: '1990-12-31', locked: true, source: 'settings', unlocks: [] }
/** The year up to the last stored session, as the app picks it. */
const RECENT_VAULT: VaultOut = { start: '2025-12-18', end: '2026-12-17', locked: true, source: 'today', unlocks: [] }
const REFUSAL = '2025-12-18 to 2026-12-17 is the vault, kept untouched for a final test. End the run by 2025-12-17, or unlock the vault in Settings.'

beforeEach(() => {
  sessionStorage.clear()
  vaultResponse = () => json(PAST_VAULT)
  runResponse = () => json({ job_id: 'job9', state: 'queued' }, 202)
  fetchMock = vi.fn<FetchFn>(async (input, init) => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    if (url.startsWith('/api/v1/health')) return json({ status: 'ok', app_version: '0', python_version: '3.12', git_commit: null, paper_only: true, latest_session: '2026-12-17', worker_online: true, queued_jobs: 0, running_jobs: 0 })
    if (url === '/api/v1/vault') return vaultResponse()
    if (url === '/api/v1/strategies') return json(STRATEGIES)
    if (url === '/api/v1/overlays') return json(OVERLAYS)
    if (url === '/api/v1/presets') return json(PRESETS)
    if (url === '/api/v1/runs/defaults') return json(DEFAULTS)
    if (url === '/api/v1/universes') return json(UNIVERSES)
    if (url.startsWith('/api/v1/data/symbols')) return json({ universe: { name: 'fake_universe', version: 1 }, latest_session: '2026-12-17', items: [] })
    if (url.startsWith('/api/v1/data/quality')) return json({ counts: { ok: 0, warn: 0, error: 0 }, reports: [] })
    if (url.startsWith('/api/v1/trials/')) return json({ family: decodeURIComponent(url.split('/trials/')[1]!), trial_count: 3, next_trial: 4, sharpe_std: 0.3, expected_max_sharpe: 0.4 })
    if (url === '/api/v1/runs' && method === 'POST') return runResponse()
    if (url.startsWith('/api/v1/runs?')) return json({ total: 0, items: [] })
    if (url.startsWith('/api/v1/jobs/job9')) return json({ id: 'job9', kind: 'backtest', lane: 'backtest', title: 'Backtest sma_cross on fake_universe v1', state: 'running', progress: 0.4, created_at: '2026-12-18T22:00:00Z', started_at: '2026-12-18T22:00:00Z', finished_at: null, cancel_requested: false, events: [], result: null, error: null })
    return json({ title: 'Not Found', status: 404 }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
  vi.stubGlobal('EventSource', undefined)
  // jsdom has no ResizeObserver, which the radio group needs to size its hidden form input.
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  )
})

afterEach(() => {
  vi.unstubAllGlobals()
})

function renderLab(path = '/lab') {
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <AppProviders client={client}>
      <RouterProvider router={router} />
    </AppProviders>,
  )
  return router
}

function posted(): Record<string, unknown> {
  const call = fetchMock.mock.calls.find(([url, init]) => String(url) === '/api/v1/runs' && init?.method === 'POST')
  return JSON.parse(String(call?.[1]?.body)) as Record<string, unknown>
}

describe('Lab page', () => {
  it('generates the parameter and cost forms from the schemas, with defaults', async () => {
    renderLab()
    expect(await screen.findByLabelText('Fast')).toHaveValue(50)
    expect(screen.getByLabelText('Slow')).toHaveValue(200)
    expect(screen.getByText(/Range 2 – 250/)).toBeInTheDocument()
    expect(screen.getByLabelText('Commission (bps)')).toHaveValue(5)
    expect(screen.getByLabelText('Allow shorting')).not.toBeChecked()
    expect(await screen.findByText('trial #4')).toBeInTheDocument()
    expect(screen.getByText(/sma_cross:fake_universe/)).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'Reference' })).toBeChecked()
    expect(screen.getByText(/No overlay: the strategy/)).toBeInTheDocument()
  })

  it('disables an engine that is not installed and says why', async () => {
    renderLab()
    await screen.findByLabelText('Fast')
    const nautilus = screen.getByRole('radio', { name: 'NautilusTrader' })
    expect(nautilus).toBeDisabled()
    expect(nautilus).toHaveAccessibleDescription('Not installed: run just setup')
    expect(screen.getByText('Not installed: run just setup')).toBeVisible()
  })

  it('submits the chosen engine', async () => {
    const user = userEvent.setup()
    renderLab()
    await screen.findByLabelText('Fast')
    await user.click(screen.getByRole('radio', { name: 'Backtrader' }))
    expect(screen.getByRole('radio', { name: 'Backtrader' })).toBeChecked()
    expect(screen.getByRole('radio', { name: 'Reference' })).not.toBeChecked()
    await user.click(screen.getByRole('button', { name: /Run backtest/ }))
    await screen.findByLabelText(/Job Backtest/)
    expect(posted()).toMatchObject({ engine: 'backtrader' })
  })

  it('shows the parity of the current strategy, or of the stack', async () => {
    const user = userEvent.setup()
    renderLab()
    await screen.findByLabelText('Fast')
    const backtrader = () => screen.getByRole('radio', { name: 'Backtrader' })
    expect(backtrader()).toHaveAccessibleDescription('exact backtrader on sma_cross.')
    await user.click(screen.getByLabelText('Strategy'))
    await user.click(await screen.findByRole('option', { name: 'Buy and hold' }))
    expect(backtrader()).toHaveAccessibleDescription('approximate backtrader on buy_and_hold.')
    await user.click(screen.getByRole('radio', { name: 'Stack' }))
    expect(backtrader()).toHaveAccessibleDescription('not tested backtrader on stack.')
  })

  it('selects an engine with the arrow keys, skipping the one not installed', async () => {
    const user = userEvent.setup()
    renderLab()
    await screen.findByLabelText('Fast')
    const reference = screen.getByRole('radio', { name: 'Reference' })
    const backtrader = screen.getByRole('radio', { name: 'Backtrader' })
    reference.focus()
    // The key stays down while the focus moves, as with a real key press.
    await user.keyboard('{ArrowRight>}')
    await waitFor(() => expect(backtrader).toBeChecked())
    await user.keyboard('{/ArrowRight}')
    expect(backtrader).toHaveFocus()
    await user.keyboard('{ArrowRight>}')
    await waitFor(() => expect(reference).toBeChecked())
    await user.keyboard('{/ArrowRight}')
  })

  it('warns when the chosen engine cannot run the settings, without changing them', async () => {
    const user = userEvent.setup()
    renderLab()
    await screen.findByLabelText('Fast')
    await user.click(screen.getByLabelText('Price basis'))
    await user.click(await screen.findByRole('option', { name: /Raw/ }))
    expect(screen.queryByText(/cannot run these settings/)).not.toBeInTheDocument()
    await user.click(screen.getByRole('radio', { name: 'Backtrader' }))
    expect(screen.getByText(/Backtrader cannot run these settings \(adjusted prices only\)/)).toBeInTheDocument()
    expect(screen.getByLabelText('Price basis')).toHaveTextContent(/Raw/)
  })

  it('shows the API refusal at the engine selector until the engine changes', async () => {
    const message = 'Backtrader runs on adjusted prices only'
    runResponse = () => json({ type: 'about:blank', title: 'Validation failed', status: 422, errors: [{ loc: ['body', 'engine'], msg: message, type: 'value_error' }] }, 422)
    const user = userEvent.setup()
    renderLab()
    await screen.findByLabelText('Fast')
    await user.click(screen.getByRole('radio', { name: 'Backtrader' }))
    await user.click(screen.getByRole('button', { name: /Run backtest/ }))
    const alert = await screen.findByText(message)
    expect(screen.getByRole('radiogroup', { name: 'Engine' }).parentElement).toContainElement(alert)
    expect(screen.queryByText('The API rejected the run')).not.toBeInTheDocument()
    await user.click(screen.getByRole('radio', { name: 'Reference' }))
    expect(screen.queryByText(message)).not.toBeInTheDocument()
  })

  it('keeps the engine of a cloned run', async () => {
    const config = { strategy: 'sma_cross', params: { fast: 10, slow: 30 }, universe: 'fake_universe', universe_version: 1, start: '2020-01-02', end: '2023-12-29', engine: 'backtrader', execution: DEFAULTS.execution }
    const base = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation(async (input, init) => (String(input) === '/api/v1/runs/r1' ? json({ run_id: 'r1', config }) : base(input, init)))
    const user = userEvent.setup()
    renderLab('/lab?from=r1')
    expect(await screen.findByText('Cloned from run r1')).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'Backtrader' })).toBeChecked()
    await user.click(screen.getByRole('button', { name: /Run backtest/ }))
    await screen.findByLabelText(/Job Backtest/)
    expect(posted()).toMatchObject({ engine: 'backtrader' })
  })

  it('validates against the schema bounds before submitting', async () => {
    const user = userEvent.setup()
    renderLab()
    const fast = await screen.findByLabelText('Fast')
    await user.clear(fast)
    await user.type(fast, '1')
    await user.click(screen.getByRole('button', { name: /Run backtest/ }))
    expect(await screen.findByText('Must be at least 2')).toBeInTheDocument()
    expect(fetchMock.mock.calls.some(([url, init]) => String(url) === '/api/v1/runs' && init?.method === 'POST')).toBe(false)
  })

  it('submits the run request and follows the job', async () => {
    const user = userEvent.setup()
    renderLab()
    const fast = await screen.findByLabelText('Fast')
    await user.clear(fast)
    await user.type(fast, '20')
    await user.click(screen.getByRole('button', { name: /Run backtest/ }))
    expect(await screen.findByLabelText(/Job Backtest sma_cross/)).toBeInTheDocument()
    const body = posted()
    expect(body).toMatchObject({
      strategy: 'sma_cross',
      params: { fast: 20, slow: 200 },
      universe: 'fake_universe',
      symbols: null,
      start: '2016-12-17',
      end: '2026-12-17',
      initial_capital: 100000,
      benchmark: 'FAKEB',
      price_basis: 'adjusted',
      seed: 0,
    })
    expect(body.execution).toMatchObject({ commission_bps: 5, fill_timing: 'next_open' })
    expect(sessionStorage.getItem('shadowdesk.lab.job')).toBe('job9')
  })

  it('maps server validation errors onto the fields', async () => {
    runResponse = () =>
      json(
        {
          type: 'about:blank',
          title: 'Validation failed',
          status: 422,
          errors: [
            { loc: ['body', 'params', 'slow'], msg: 'slow must exceed fast', type: 'value_error' },
            { loc: ['body', 'symbols'], msg: 'no symbol has usable data: ingest them first', type: 'value_error' },
          ],
        },
        422,
      )
    const user = userEvent.setup()
    renderLab()
    await user.click(await screen.findByRole('button', { name: /Run backtest/ }))
    expect(await screen.findByText('slow must exceed fast')).toBeInTheDocument()
    expect(screen.getByText('no symbol has usable data: ingest them first')).toBeInTheDocument()
  })

  it('switching strategy resets its parameters', async () => {
    const user = userEvent.setup()
    renderLab()
    await screen.findByLabelText('Fast')
    await user.click(screen.getByLabelText('Strategy'))
    await user.click(await screen.findByRole('option', { name: 'Buy and hold' }))
    expect(await screen.findByText('This strategy has no parameters.')).toBeInTheDocument()
    expect(within(screen.getByRole('main')).queryByLabelText('Fast')).not.toBeInTheDocument()
  })

  it('loads the Desk Stack preset and submits a stack', async () => {
    const user = userEvent.setup()
    renderLab()
    await screen.findByLabelText('Fast')
    await user.click(await screen.findByRole('button', { name: /Desk Stack/ }))
    expect(screen.getByRole('radio', { name: 'Stack' })).toBeChecked()
    expect(await screen.findByText(/stack:buy_and_hold\+sma_cross/)).toBeInTheDocument()
    expect(screen.getByText(/may lift gross exposure to 2x/)).toBeInTheDocument()
    const stackList = screen.getByRole('list', { name: 'Overlay stack' })
    expect(within(stackList).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      expect.stringContaining('Regime gate'),
      expect.stringContaining('Volatility target'),
    ])
    await user.click(screen.getByRole('button', { name: /Run backtest/ }))
    await screen.findByLabelText(/Job Backtest/)
    const body = posted()
    expect(body).toMatchObject({
      strategy: 'stack',
      params: {},
      universe: null,
      symbols: null,
      sleeves: [
        { strategy: 'sma_cross', params: { fast: 50, slow: 200 }, universe: 'fake_universe', symbols: null },
        { strategy: 'buy_and_hold', params: {}, universe: null, symbols: ['FAKEA'] },
      ],
      overlays: [
        { id: 'regime_gate', params: { adx_window: 14 } },
        { id: 'vol_target', params: { target_vol: 0.1, max_leverage: 2 } },
      ],
    })
  })

  it('reorders overlays with buttons and flags a bad stage order', async () => {
    const user = userEvent.setup()
    renderLab()
    await screen.findByLabelText('Fast')
    await user.click(screen.getByLabelText('Add an overlay'))
    await user.click(await screen.findByRole('option', { name: /Volatility target/ }))
    await user.click(screen.getByLabelText('Add an overlay'))
    await user.click(await screen.findByRole('option', { name: /Regime gate/ }))
    // Inserted by stage: the each-sleeve gate goes before the portfolio vol target.
    const list = () => within(screen.getByRole('list', { name: 'Overlay stack' })).getAllByRole('listitem')
    expect(list()[0]).toHaveTextContent('Regime gate')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Move Regime gate down' }))
    expect(list()[0]).toHaveTextContent('Volatility target')
    expect(screen.getByRole('alert')).toHaveTextContent(/stage order/)
    await user.click(screen.getByRole('button', { name: 'Remove Volatility target' }))
    expect(list()).toHaveLength(1)
  })
})

const dates = () => [screen.getByLabelText<HTMLInputElement>('Start').value, screen.getByLabelText<HTMLInputElement>('End').value]

async function setDate(user: ReturnType<typeof userEvent.setup>, label: 'Start' | 'End', value: string) {
  const input = screen.getByLabelText(label)
  await user.clear(input)
  await user.type(input, value)
}

describe('Lab page and the vault', () => {
  it('shows the vault and ends the default period and the presets the day before it', async () => {
    vaultResponse = () => json(RECENT_VAULT)
    const user = userEvent.setup()
    renderLab()
    expect(await screen.findByText('Vault locked: 2025-12-18 to 2026-12-17.')).toBeInTheDocument()
    await screen.findByLabelText('Fast')
    await waitFor(() => expect(dates()).toEqual(['2015-12-17', '2025-12-17']))
    await user.click(screen.getByRole('button', { name: 'Last 5 years' }))
    expect(dates()).toEqual(['2020-12-17', '2025-12-17'])
    await user.click(screen.getByRole('button', { name: 'YTD' }))
    expect(dates()).toEqual(['2025-01-01', '2025-12-17'])
    await user.click(screen.getByRole('button', { name: 'Max available' }))
    expect(dates()).toEqual(['2005-12-17', '2025-12-17'])
    expect(screen.queryByText(/is the vault/)).not.toBeInTheDocument()
  })

  it('explains an overlap before submitting, the last allowed day being the boundary', async () => {
    vaultResponse = () => json(RECENT_VAULT)
    const user = userEvent.setup()
    renderLab()
    await screen.findByText(/Vault locked/)
    await screen.findByLabelText('Fast')
    await setDate(user, 'End', '2025-12-18')
    expect(screen.getByText(REFUSAL)).toBeInTheDocument()
    expect(screen.getByLabelText('End')).toHaveAttribute('aria-invalid', 'true')
    await setDate(user, 'End', '2025-12-17')
    expect(screen.queryByText(REFUSAL)).not.toBeInTheDocument()
  })

  it('allows a run entirely after the vault', async () => {
    const user = userEvent.setup()
    vaultResponse = () => json({ ...PAST_VAULT, start: '2020-01-01', end: '2020-12-31' })
    renderLab()
    await screen.findByText(/Vault locked/)
    await screen.findByLabelText('Fast')
    await setDate(user, 'End', '2026-12-17')
    await setDate(user, 'Start', '2020-12-31')
    expect(screen.getByText(/is the vault/)).toBeInTheDocument()
    await setDate(user, 'Start', '2021-01-01')
    expect(screen.queryByText(/is the vault/)).not.toBeInTheDocument()
  })

  it('moves untouched default dates when the vault answers late', async () => {
    let answer!: (response: Response) => void
    vaultResponse = () => new Promise<Response>((resolve) => (answer = resolve))
    renderLab()
    await screen.findByLabelText('Fast')
    expect(screen.getByText('Checking the vault…')).toBeInTheDocument()
    expect(dates()).toEqual(['2016-12-17', '2026-12-17'])
    answer(json(RECENT_VAULT))
    await waitFor(() => expect(dates()).toEqual(['2015-12-17', '2025-12-17']))
  })

  it('keeps dates the user set when the vault answers late, and shows the problem', async () => {
    let answer!: (response: Response) => void
    vaultResponse = () => new Promise<Response>((resolve) => (answer = resolve))
    const user = userEvent.setup()
    renderLab()
    await screen.findByLabelText('Fast')
    await setDate(user, 'Start', '2019-01-02')
    answer(json(RECENT_VAULT))
    expect(await screen.findByText(REFUSAL)).toBeInTheDocument()
    expect(dates()).toEqual(['2019-01-02', '2026-12-17'])
  })

  it('keeps the dates of a cloned run that reaches into the vault', async () => {
    vaultResponse = () => json(RECENT_VAULT)
    const config = { strategy: 'sma_cross', params: { fast: 10, slow: 30 }, universe: 'fake_universe', universe_version: 1, start: '2020-01-02', end: '2026-06-30', execution: DEFAULTS.execution }
    const base = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation(async (input, init) => (String(input) === '/api/v1/runs/r1' ? json({ run_id: 'r1', config }) : base(input, init)))
    renderLab('/lab?from=r1')
    expect(await screen.findByText(REFUSAL)).toBeInTheDocument()
    expect(dates()).toEqual(['2020-01-02', '2026-06-30'])
  })

  it('does not claim there is no vault when it cannot be read, and shows the refusal at the end date', async () => {
    vaultResponse = () => json({ title: 'Internal Server Error', status: 500 }, 500)
    runResponse = () => json({ title: 'Validation failed', status: 422, errors: [{ loc: ['body', 'end'], msg: REFUSAL, type: 'value_error' }] }, 422)
    const user = userEvent.setup()
    renderLab()
    expect(await screen.findByText(/Vault state unknown/)).toBeInTheDocument()
    await user.click(await screen.findByRole('button', { name: /Run backtest/ }))
    expect(await screen.findByText(REFUSAL)).toBeInTheDocument()
    expect(screen.getByLabelText('End')).toHaveAccessibleDescription(REFUSAL)
    expect(posted()).toMatchObject({ end: '2026-12-17' })
  })

  it('allows the dates after the vault is unlocked in Settings', async () => {
    let vault = RECENT_VAULT
    vaultResponse = () => json(vault)
    const base = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input)
      if (url === '/api/v1/settings') {
        return json({ schedule: {}, costs: {}, features: {}, vault: { start: null, end: null }, sources: {} })
      }
      if (url === '/api/v1/vault/unlock') {
        vault = { ...vault, locked: false }
        return json(vault)
      }
      return base(input, init)
    })
    const user = userEvent.setup()
    const router = renderLab()
    await screen.findByText(/Vault locked/)
    await screen.findByLabelText('Fast')
    await setDate(user, 'End', '2026-06-30')
    expect(screen.getByText(REFUSAL)).toBeInTheDocument()

    await router.navigate('/settings')
    await user.click(await screen.findByRole('button', { name: /Unlock the vault/ }))
    const dialog = within(await screen.findByRole('dialog'))
    await user.type(dialog.getByLabelText('Reason'), 'Final test of the stack')
    await user.type(dialog.getByLabelText('Type "unlock" to confirm'), 'unlock')
    await user.click(dialog.getByRole('button', { name: 'Unlock the vault' }))
    expect(await screen.findByText('Unlocked')).toBeInTheDocument()

    await router.navigate('/lab')
    expect(await screen.findByText(/Vault unlocked .*tagged post-vault/)).toBeInTheDocument()
    expect(dates()[1]).toBe('2026-06-30')
    expect(screen.queryByText(REFUSAL)).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Last 10 years' }))
    expect(dates()).toEqual(['2016-12-17', '2026-12-17'])
  })
})

describe('date presets and the vault', () => {
  const latest = '2026-12-17'
  const past = { start: '1990-01-01', end: '1990-12-31', locked: true }

  it('leaves a preset that does not overlap alone', () => {
    expect(presetRange('10y', latest, '1985-01-02', past)).toEqual({ start: '2016-12-17', end: latest })
  })

  it('takes the longer side of a past vault for "max"', () => {
    expect(presetRange('max', latest, '1985-01-02', past)).toEqual({ start: '1991-01-01', end: latest })
  })

  it('ignores an unlocked vault', () => {
    expect(presetRange('5y', latest, null, { ...RECENT_VAULT, locked: false })).toEqual({ start: '2021-12-17', end: latest })
  })
})
