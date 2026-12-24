import { QueryClient } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { StudyOut, WalkForwardOut, WalkForwardResult } from '@/api/generated/model'
import { AppProviders } from '@/AppProviders'
import { WalkForwardPanel } from '@/features/walkforward/WalkForwardPanel'

vi.mock('@/components/charts/EChart', () => ({ EChart: ({ label }: { label: string }) => <div role="img" aria-label={label} /> }))

const RUN = 'r-20261201-000000-aaaaaa'
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

const integer = (title: string) => ({ type: 'integer', title, minimum: 1, maximum: 500, default: 10 })
const RUN_DETAIL = {
  run_id: RUN,
  config: { strategy: 'sma_cross', engine: 'fast', params: { fast: 10, slow: 100 }, start: '2015-01-01', end: '2020-12-31' },
  trials: { family: 'sma_cross:fake' },
  assumptions: {
    engine: 'fast',
    price_basis: 'adjusted',
    fill_timing: 'same_close',
    fill_timing_label: 'Same close',
    commission: '1 bps',
    slippage: '2 bps',
    frictionless: true,
  },
}
const STRATEGIES = [{ id: 'sma_cross', name: 'SMA cross', params_schema: { type: 'object', properties: { fast: integer('Fast'), slow: integer('Slow') } } }]

const study = (extra: Partial<StudyOut> = {}): StudyOut => ({
  study_id: 's1',
  kind: 'walk_forward',
  state: 'succeeded',
  created_at: '2026-12-20T10:00:00Z',
  finished_at: null,
  job_id: 'j1',
  base_run_id: RUN,
  research_family: 'sma_cross:fake',
  label: 'Walk-forward of fast',
  post_vault: false,
  error: null,
  ...extra,
})

const RESULT: WalkForwardResult = {
  windows: [
    {
      index: 0,
      in_sample_start: '2015-01-02',
      in_sample_end: '2017-12-29',
      out_of_sample_start: '2018-01-02',
      out_of_sample_end: '2018-12-31',
      chosen: { 'params.fast': 20 },
      in_sample: 1.1,
      out_of_sample: 0.6,
      out_of_sample_return: 0.05,
    },
    {
      index: 1,
      in_sample_start: '2016-01-04',
      in_sample_end: '2018-12-31',
      out_of_sample_start: '2019-01-02',
      out_of_sample_end: '2019-12-31',
      chosen: null,
      in_sample: null,
      out_of_sample: null,
      out_of_sample_return: 0.001,
    },
  ],
  sessions: ['2018-01-02', '2019-12-31'],
  equity: [100_000, 105_000],
  metrics: { sharpe: 0.45, cagr: 0.07, max_drawdown: -0.15, calmar: 0.47 },
  in_sample_mean: 1,
  out_of_sample: 0.45,
  degradation: 0.45,
  warnings: ['A data warning'],
}

const out = (extra: Partial<WalkForwardOut> = {}, result: Partial<WalkForwardResult> = {}): WalkForwardOut => ({
  study: study(),
  request: { run_id: RUN, axes: [{ path: 'params.fast', values: [10, 20] }], in_sample_years: 3, out_of_sample_years: 1, anchored: false, objective: 'sharpe' },
  trials: { family: 'sma_cross:fake', trial_count: 12, dsr: 0.41, expected_max_sharpe: 0.8, post_vault: false },
  result: { ...RESULT, ...result },
  ...extra,
})

/** Answers by URL (without query); unknown ones are 404. */
function mockApi(routes: Record<string, () => Response> = {}) {
  const all: Record<string, () => Response> = {
    'GET /api/v1/runs': () => json({ total: 1, items: [{ run_id: RUN, strategy: 'sma_cross', universe: 'fake v1', symbols: 2, first_session: '2015-01-02', last_session: '2020-12-31' }] }),
    [`GET /api/v1/runs/${RUN}`]: () => json(RUN_DETAIL),
    'GET /api/v1/runs/defaults': () => json({ engines: [{ name: 'reference', label: 'Reference engine' }, { name: 'fast', label: 'Fast engine' }] }),
    'GET /api/v1/strategies': () => json(STRATEGIES),
    'GET /api/v1/overlays': () => json([]),
    'GET /api/v1/trials/sma_cross%3Afake': () => json({ trial_count: 12 }),
    'GET /api/v1/trials/sma_cross:fake': () => json({ trial_count: 12 }),
    'GET /api/v1/validation/studies': () => json([]),
    ...routes,
  }
  const mock = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(async (input, init) => {
    const key = `${init?.method ?? 'GET'} ${String(input).split('?')[0]}`
    return all[key]?.() ?? json({ title: 'Not Found', status: 404 }, 404)
  })
  vi.stubGlobal('fetch', mock)
  return mock
}

function show(path = `/sweeps?run=${RUN}`) {
  const router = createMemoryRouter([{ path: '/sweeps', element: <WalkForwardPanel /> }], { initialEntries: [path] })
  render(
    <AppProviders client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <RouterProvider router={router} />
    </AppProviders>,
  )
  return router
}

afterEach(() => vi.unstubAllGlobals())

type User = ReturnType<typeof userEvent.setup>

async function fillAxis(user: User, values = '10, 20') {
  await user.click(await screen.findByLabelText('Parameter 1'))
  await user.click(screen.getByRole('option', { name: 'Fast' }))
  await user.type(screen.getByLabelText('Values of axis 1, comma-separated'), values)
}

async function retype(user: User, label: string, value: string) {
  await user.clear(screen.getByLabelText(label))
  await user.type(screen.getByLabelText(label), value)
}

const submitButton = () => screen.getByRole('button', { name: 'Run walk-forward' })
const posted = (mock: ReturnType<typeof mockApi>) => JSON.parse(String(mock.mock.calls.find(([, init]) => init?.method === 'POST')![1]!.body)) as unknown
const accepted = () => json({ study_id: 's1', job_id: 'j1', state: 'queued' }, 202)

describe('WalkForwardPanel form', () => {
  it('submits exactly the default request and keeps the other URL parameters', async () => {
    const user = userEvent.setup()
    const mock = mockApi({ 'POST /api/v1/walkforward': accepted })
    const router = show(`/sweeps?run=${RUN}&tab=walk-forward`)
    await fillAxis(user)
    expect(screen.getByText('2 parameter sets')).toBeInTheDocument()
    expect(await screen.findByText('Adds 2 trials to this family (now 12).')).toBeInTheDocument()
    expect(screen.queryByLabelText('Seed')).not.toBeInTheDocument()
    await user.click(submitButton())
    await waitFor(() => expect(router.state.location.search).toBe(`?run=${RUN}&tab=walk-forward&study=s1`))
    expect(posted(mock)).toEqual({
      run_id: RUN,
      axes: [{ path: 'params.fast', values: [10, 20] }],
      anchored: false,
      in_sample_years: 3,
      out_of_sample_years: 1,
      objective: 'sharpe',
      max_points: 50,
    })
  })

  it('submits a changed set with a random draw and its seed', async () => {
    const user = userEvent.setup()
    const mock = mockApi({ 'POST /api/v1/walkforward': accepted })
    show()
    await fillAxis(user, '10, 20, 30')
    await retype(user, 'In-sample years', '5')
    await retype(user, 'Out-of-sample years', '2')
    await user.click(screen.getByLabelText('Window type'))
    await user.click(screen.getByRole('option', { name: 'Anchored' }))
    await user.click(screen.getByLabelText('Objective'))
    await user.click(screen.getByRole('option', { name: 'Calmar' }))
    await retype(user, 'Max parameter sets', '2')
    expect(screen.getByText('2 parameter sets drawn from 3 combinations')).toBeInTheDocument()
    await retype(user, 'Seed', '7')
    await retype(user, 'End', '2019-12-31')
    await user.click(submitButton())
    await waitFor(() =>
      expect(posted(mock)).toEqual({
        run_id: RUN,
        axes: [{ path: 'params.fast', values: [10, 20, 30] }],
        anchored: true,
        in_sample_years: 5,
        out_of_sample_years: 2,
        objective: 'calmar',
        max_points: 2,
        seed: 7,
        end: '2019-12-31',
      }),
    )
  })

  it('allows one parameter set and blocks years out of range', async () => {
    const user = userEvent.setup()
    mockApi()
    show()
    await fillAxis(user, '10')
    expect(screen.getByText('1 parameter set')).toBeInTheDocument()
    expect(submitButton()).toBeEnabled()
    await retype(user, 'In-sample years', '11')
    expect(screen.getByRole('alert')).toHaveTextContent('from 1 to 10')
    expect(submitButton()).toBeDisabled()
  })

  it('puts a refusal at its input and drops it on a change', async () => {
    const user = userEvent.setup()
    let loc: (string | number)[] = ['body', 'axes', 0, 'values']
    mockApi({ 'POST /api/v1/walkforward': () => json({ title: 'Invalid', status: 422, errors: [{ loc, msg: 'Refused here', type: 'value_error' }] }, 422) })
    show()
    await fillAxis(user)
    await user.click(submitButton())
    await waitFor(() => expect(screen.getByLabelText('Values of axis 1, comma-separated')).toHaveAccessibleDescription(/Refused here/))
    await user.type(screen.getByLabelText('Values of axis 1, comma-separated'), ', 30')
    expect(screen.queryByText('Refused here')).not.toBeInTheDocument()

    for (const [field, label] of [
      ['start', 'Start'],
      ['in_sample_years', 'In-sample years'],
    ] as const) {
      loc = ['body', field]
      await user.click(submitButton())
      await waitFor(() => expect(screen.getByLabelText(label)).toHaveAccessibleDescription('Refused here'))
      expect(screen.getByLabelText(label)).toHaveAttribute('aria-invalid', 'true')
      await retype(user, 'Max parameter sets', '50')
      expect(screen.queryByText('Refused here')).not.toBeInTheDocument()
    }
  })
})

const cells = () =>
  within(screen.getByRole('table', { name: 'Walk-forward windows' }))
    .getAllByRole('row')
    .slice(1)
    .map((row) => within(row).getAllByRole('cell').map((c) => c.textContent))

describe('WalkForwardPanel report', () => {
  it('reopens from the URL with headline, windows, assumptions and warnings', async () => {
    mockApi({ 'GET /api/v1/walkforward/s1': () => json(out()) })
    show('/sweeps?study=s1')
    expect(await screen.findByRole('heading', { name: 'Walk-forward of fast' })).toBeInTheDocument()
    expect(screen.getByText('Out-of-sample Sharpe 0.45')).toBeInTheDocument()
    expect(screen.getByText('12 trials · DSR 41 %')).toBeInTheDocument()
    const headline = screen.getByRole('region', { name: 'Out-of-sample result' })
    expect(headline).toHaveTextContent('Out-of-sample CAGR+7.00 %')
    expect(headline).toHaveTextContent('Out-of-sample Max drawdown-15.00 %')
    expect(headline).toHaveTextContent('Degradation ratio45 %')
    expect(headline).toHaveTextContent('Out of sample, the strategy kept 45 % of its in-sample Sharpe.')
    expect(headline).toHaveTextContent('Average in-sample Sharpe 1.00')
    await waitFor(() =>
      expect(cells()).toEqual([
        ['1', '2015-01-02 → 2017-12-29', '2018-01-02 → 2018-12-31', 'Fast 20', '1.10', '0.60', '+5.00 %'],
        ['2', '2016-01-04 → 2018-12-31', '2019-01-02 → 2019-12-31', 'None: stayed in cash', '—', '—', '+0.10 %'],
      ]),
    )
    const assumptions = screen.getByRole('region', { name: 'Assumptions and limits' })
    await waitFor(() => expect(assumptions).toHaveTextContent('EngineReference engine'))
    expect(assumptions).not.toHaveTextContent('Fast engine')
    for (const text of ['Adjusted prices', 'Same close', '1 bps', '2 bps', 'Frictionless', 'Same-close fills', '12 in sma_cross:fake', 'not charged'])
      expect(assumptions).toHaveTextContent(text)
    expect(screen.getByRole('img', { name: /^Out-of-sample equity/ })).toBeInTheDocument()
    expect(screen.getByText('A data warning')).toBeInTheDocument()
  })

  it('shows n/a and the reason without a ratio, and the report without the base run', async () => {
    mockApi({
      'GET /api/v1/walkforward/s1': () => json(out({}, { degradation: null, in_sample_mean: -0.1, equity: [], sessions: [] })),
      [`GET /api/v1/runs/${RUN}`]: () => json({ title: 'Not Found', status: 404 }, 404),
    })
    show('/sweeps?study=s1')
    const headline = await screen.findByRole('region', { name: 'Out-of-sample result' })
    expect(headline).toHaveTextContent('Degradation ration/a')
    expect(headline).toHaveTextContent('not positive (-0.10)')
    expect(await screen.findByText(/the base run could not be loaded/)).toBeInTheDocument()
    expect(screen.getByText('There is no out-of-sample curve to draw.')).toBeInTheDocument()
    expect(cells()[0]![3]).toBe('params.fast 20')
  })

  it('shows progress while running, then goes back to a new walk-forward', async () => {
    const user = userEvent.setup()
    const job = { id: 'j1', kind: 'walk_forward', title: 'Walk-forward', state: 'running', progress: 0.5, events: [], cancel_requested: false, result: null, error: null }
    mockApi({
      'GET /api/v1/walkforward/s1': () => json(out({ study: study({ state: 'running' }), result: null })),
      'GET /api/v1/jobs/j1': () => json(job),
    })
    const router = show('/sweeps?study=s1&tab=walk-forward')
    expect(await screen.findByRole('progressbar', { name: 'Job progress' })).toBeInTheDocument()
    expect(screen.queryByText(/Out-of-sample Sharpe/)).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'New walk-forward' }))
    expect(router.state.location.search).toBe(`?tab=walk-forward&run=${RUN}`)
  })

  it('says when the walk-forward is unknown', async () => {
    mockApi()
    show('/sweeps?study=nope')
    expect(await screen.findByRole('alert')).toHaveTextContent('There is no walk-forward nope.')
  })
})
