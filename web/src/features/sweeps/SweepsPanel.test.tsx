import { QueryClient } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { StudyOut, SweepOut, SweepPoint } from '@/api/generated/model'
import { AppProviders } from '@/AppProviders'
import { SweepsPanel } from '@/features/sweeps/SweepsPanel'

vi.mock('@/components/charts/EChart', () => ({ EChart: ({ label }: { label: string }) => <div role="img" aria-label={label} /> }))

const RUN = 'r-20261201-000000-aaaaaa'
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

const integer = (title: string) => ({ type: 'integer', title, minimum: 1, maximum: 500, default: 10 })
const RUN_DETAIL = {
  run_id: RUN,
  config: { strategy: 'sma_cross', params: { fast: 10, slow: 100 }, start: '2015-01-01', end: '2020-12-31' },
  trials: { family: 'sma_cross:fake' },
}
const STRATEGIES = [{ id: 'sma_cross', name: 'SMA cross', params_schema: { type: 'object', properties: { fast: integer('Fast'), slow: integer('Slow') } } }]

const study = (extra: Partial<StudyOut> = {}): StudyOut => ({
  study_id: 's1',
  kind: 'sweep',
  state: 'succeeded',
  created_at: '2026-12-20T10:00:00Z',
  finished_at: null,
  job_id: 'j1',
  base_run_id: RUN,
  research_family: 'sma_cross:fake',
  label: 'Sweep of fast and slow',
  post_vault: false,
  error: null,
  ...extra,
})

const point = (index: number, fast: number, slow: number, sharpe: number | null, extra: Partial<SweepPoint> = {}): SweepPoint => ({
  index,
  values: { 'params.fast': fast, 'params.slow': slow },
  config_hash: `h${index}`,
  sharpe,
  cagr: 0.1,
  calmar: 0.5,
  max_drawdown: -0.2,
  volatility: 0.1,
  turnover: 2,
  psr: 0.9,
  trades: 10,
  dsr: 0.4,
  error: null,
  ...extra,
})

const sweep = (points: SweepPoint[], extra: Partial<SweepOut> = {}): SweepOut => ({
  study: study(),
  request: { run_id: RUN, axes: [] },
  trials: { family: 'sma_cross:fake', trial_count: 12, dsr: 0.41, expected_max_sharpe: 0.8, post_vault: false },
  result: {
    axes: [
      { path: 'params.fast', values: [20, 10] },
      { path: 'params.slow', values: [100, 200] },
    ],
    points,
    warnings: ['A data warning'],
  },
  ...extra,
})

/** Answers by URL (without query); unknown ones are 404. */
function mockApi(routes: Record<string, () => Response> = {}) {
  const all: Record<string, () => Response> = {
    'GET /api/v1/runs': () => json({ total: 1, items: [{ run_id: RUN, strategy: 'sma_cross', universe: 'fake v1', symbols: 2, first_session: '2015-01-02', last_session: '2020-12-31' }] }),
    [`GET /api/v1/runs/${RUN}`]: () => json(RUN_DETAIL),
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
  const router = createMemoryRouter([{ path: '/sweeps', element: <SweepsPanel /> }], { initialEntries: [path] })
  render(
    <AppProviders client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <RouterProvider router={router} />
    </AppProviders>,
  )
  return router
}

afterEach(() => vi.unstubAllGlobals())

type User = ReturnType<typeof userEvent.setup>

async function fillTwoAxes(user: User) {
  await user.click(await screen.findByLabelText('Parameter 1'))
  await user.click(screen.getByRole('option', { name: 'Fast' }))
  await user.type(screen.getByLabelText('Values of axis 1, comma-separated'), '10, 20')
  await user.click(screen.getByRole('button', { name: 'Add a parameter' }))
  await user.click(screen.getByLabelText('Parameter 2'))
  await user.click(screen.getByRole('option', { name: 'Slow' }))
  await user.click(within(screen.getByRole('group', { name: 'Value input of axis 2' })).getByRole('button', { name: 'Range' }))
  await user.type(screen.getByLabelText('From (axis 2)'), '100')
  await user.type(screen.getByLabelText('To (axis 2)'), '200')
  await user.type(screen.getByLabelText('Step (axis 2)'), '50')
}

const submitButton = () => screen.getByRole('button', { name: 'Run sweep' })
const posted = (mock: ReturnType<typeof mockApi>) => JSON.parse(String(mock.mock.calls.find(([, init]) => init?.method === 'POST')![1]!.body)) as unknown
const AXES = [
  { path: 'params.fast', values: [10, 20] },
  { path: 'params.slow', values: [100, 150, 200] },
]

describe('SweepsPanel form', () => {
  it('counts points and trials, and submits exactly the request', async () => {
    const user = userEvent.setup()
    const mock = mockApi({ 'POST /api/v1/sweeps': () => json({ study_id: 's1', job_id: 'j1', state: 'queued' }, 202) })
    const router = show(`/sweeps?run=${RUN}&tab=sweeps`)
    await fillTwoAxes(user)
    expect(screen.getByText('6 points')).toBeInTheDocument()
    expect(await screen.findByText('Adds 6 trials to this family (now 12).')).toBeInTheDocument()
    expect(screen.getByLabelText('Start')).toHaveValue('2015-01-01')
    await user.click(submitButton())
    await waitFor(() => expect(router.state.location.search).toBe(`?run=${RUN}&tab=sweeps&study=s1`))
    expect(posted(mock)).toEqual({ run_id: RUN, axes: AXES, method: 'grid', max_points: 100 })
  })

  it('sends a changed end date and the seed of a random draw', async () => {
    const user = userEvent.setup()
    const mock = mockApi({ 'POST /api/v1/sweeps': () => json({ study_id: 's1', job_id: 'j1', state: 'queued' }, 202) })
    show()
    await fillTwoAxes(user)
    await user.click(screen.getByLabelText('Method'))
    await user.click(screen.getByRole('option', { name: 'Random draw' }))
    await user.clear(screen.getByLabelText('Max points'))
    await user.type(screen.getByLabelText('Max points'), '4')
    expect(screen.getByText('4 points drawn from 6 combinations')).toBeInTheDocument()
    await user.clear(screen.getByLabelText('End'))
    await user.type(screen.getByLabelText('End'), '2019-12-31')
    await user.click(submitButton())
    await waitFor(() => expect(posted(mock)).toEqual({ run_id: RUN, axes: AXES, method: 'random', max_points: 4, seed: 0, end: '2019-12-31' }))
  })

  it('blocks a grid above the maximum and fewer than two points', async () => {
    const user = userEvent.setup()
    mockApi()
    show()
    await fillTwoAxes(user)
    await user.clear(screen.getByLabelText('Max points'))
    await user.type(screen.getByLabelText('Max points'), '5')
    expect(screen.getByRole('alert')).toHaveTextContent('The grid has 6 points, more than the maximum of 5. Use fewer values or a random draw.')
    expect(submitButton()).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Remove axis 2' }))
    await user.clear(screen.getByLabelText('Values of axis 1, comma-separated'))
    await user.type(screen.getByLabelText('Values of axis 1, comma-separated'), '10')
    expect(screen.getByRole('alert')).toHaveTextContent('at least 2 points')
    expect(submitButton()).toBeDisabled()
  })

  it('puts a refusal at its axis or at the end date, and drops it on a change', async () => {
    const user = userEvent.setup()
    let loc: (string | number)[] = ['body', 'axes', 1, 'values']
    mockApi({ 'POST /api/v1/sweeps': () => json({ title: 'Invalid', status: 422, errors: [{ loc, msg: 'Refused here', type: 'value_error' }] }, 422) })
    show()
    await fillTwoAxes(user)
    await user.click(submitButton())
    await waitFor(() => expect(screen.getByLabelText('From (axis 2)')).toHaveAccessibleDescription(/Refused here/))
    await user.type(screen.getByLabelText('Values of axis 1, comma-separated'), ', 30')
    expect(screen.queryByText('Refused here')).not.toBeInTheDocument()

    loc = ['body', 'end']
    await user.click(submitButton())
    await waitFor(() => expect(screen.getByLabelText('End')).toHaveAccessibleDescription('Refused here'))
  })

  it('shows other failures for the whole form', async () => {
    const user = userEvent.setup()
    mockApi({ 'POST /api/v1/sweeps': () => json({ title: 'Server error', status: 500, detail: 'It broke' }, 500) })
    show()
    await fillTwoAxes(user)
    await user.click(submitButton())
    expect(await screen.findByText('It broke')).toBeInTheDocument()
  })

  it('shows only the empty state and earlier sweeps without runs', async () => {
    mockApi({ 'GET /api/v1/runs': () => json({ total: 0, items: [] }) })
    show('/sweeps')
    expect(await screen.findByText('No runs yet')).toBeInTheDocument()
    expect(await screen.findByText('No earlier studies.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Run sweep' })).not.toBeInTheDocument()
  })
})

const POINTS = [
  point(0, 10, 100, 0.9),
  point(1, 10, 200, null),
  point(2, 20, 100, 1.2),
  point(3, 20, 200, null, { error: 'fast must be below slow' }),
]

const column = (name: string) => {
  const table = screen.getByRole('table', { name: 'Sweep points' })
  const at = within(table).getAllByRole('columnheader').findIndex((h) => h.textContent === name)
  return within(table)
    .getAllByRole('row')
    .slice(1)
    .map((row) => within(row).getAllByRole('cell')[at]!.textContent)
}

describe('SweepsPanel open sweep', () => {
  it('reopens from the URL with the best point, the heatmap and refused points', async () => {
    mockApi({ 'GET /api/v1/sweeps/s1': () => json(sweep(POINTS)) })
    show('/sweeps?study=s1')
    expect(await screen.findByRole('heading', { name: 'Sweep of fast and slow' })).toBeInTheDocument()
    expect(screen.getByText('Best Sharpe 1.20')).toBeInTheDocument()
    expect(screen.getByText('12 trials · DSR 41 %')).toBeInTheDocument()
    expect(screen.getByText('The best of 3 tries looks good partly by luck. The DSR corrects for that.')).toBeInTheDocument()
    expect(screen.getByText('A data warning')).toBeInTheDocument()
    expect(await screen.findByText('Fast 20, Slow 100')).toBeInTheDocument()
    const heatmap = screen.getByRole('table', { name: /Sharpe by Fast \(columns\) and Slow \(rows\)/ })
    const rows = within(heatmap).getAllByRole('row')
    expect(rows[0]).toHaveTextContent(/10.*20/)
    expect(within(rows[2]!).getAllByRole('cell').map((c) => c.textContent)).toEqual(['—no result', '—no result'])
    expect(screen.getByRole('region', { name: 'Refused points' })).toHaveTextContent('Fast 20, Slow 200: fast must be below slow')
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
  })

  it('sorts the table with missing values last both ways', async () => {
    const user = userEvent.setup()
    mockApi({ 'GET /api/v1/sweeps/s1': () => json(sweep(POINTS)) })
    show('/sweeps?study=s1')
    await screen.findByRole('table', { name: 'Sweep points' })
    const header = () => screen.getByRole('columnheader', { name: 'Sharpe' })
    expect(header()).toHaveAttribute('aria-sort', 'descending')
    expect(column('Sharpe')).toEqual(['1.20', '0.90', '—'])
    await user.click(within(header()).getByRole('button'))
    expect(header()).toHaveAttribute('aria-sort', 'ascending')
    expect(column('Sharpe')).toEqual(['0.90', '1.20', '—'])
    await user.click(await screen.findByRole('button', { name: 'Fast' }))
    expect(column('Fast')).toEqual(['10', '10', '20'])
  })

  it('marks and lists a plateau, and says why max drawdown has none', async () => {
    const user = userEvent.setup()
    mockApi({ 'GET /api/v1/sweeps/s1': () => json(sweep([point(0, 10, 100, 1), point(1, 10, 200, 1), point(2, 20, 100, 1), point(3, 20, 200, 1)])) })
    show('/sweeps?study=s1')
    const list = await screen.findByRole('list', { name: 'Robust plateau cells' })
    expect(within(list).getAllByRole('listitem')).toHaveLength(4)
    expect(screen.getAllByText('(plateau)')).toHaveLength(4)
    await user.click(screen.getByLabelText('Metric'))
    await user.click(screen.getByRole('option', { name: 'Max drawdown' }))
    expect(screen.getByText(/Plateaus are not computed for max drawdown/)).toBeInTheDocument()
    expect(screen.queryByText('(plateau)')).not.toBeInTheDocument()
  })

  it('draws one axis as a line and says when nothing has a Sharpe or a plateau', async () => {
    const one = sweep([point(0, 10, 100, null)])
    one.result!.axes = [{ path: 'params.fast', values: [10, 20] }]
    mockApi({ 'GET /api/v1/sweeps/s1': () => json(one) })
    show('/sweeps?study=s1')
    expect(await screen.findByRole('img', { name: /^Sharpe by/ })).toBeInTheDocument()
    expect(screen.getByText(/so there is no best one/)).toBeInTheDocument()
    expect(screen.getByText(/No robust plateau/)).toBeInTheDocument()
  })

  it('shows progress and no results while running, then goes back to a new sweep', async () => {
    const user = userEvent.setup()
    const job = { id: 'j1', kind: 'sweep', title: 'Sweep', state: 'running', progress: 0.5, events: [], cancel_requested: false, result: null, error: null }
    mockApi({
      'GET /api/v1/sweeps/s1': () => json(sweep([], { study: study({ state: 'running' }), result: null })),
      'GET /api/v1/jobs/j1': () => json(job),
    })
    const router = show('/sweeps?study=s1&tab=sweeps')
    expect(await screen.findByRole('progressbar', { name: 'Job progress' })).toBeInTheDocument()
    expect(screen.queryByText(/Best Sharpe/)).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: RUN })).toHaveAttribute('href', `/runs/${RUN}`)
    await user.click(screen.getByRole('button', { name: 'New sweep' }))
    expect(router.state.location.search).toBe(`?tab=sweeps&run=${RUN}`)
  })

  it('shows the results once a running sweep has ended', async () => {
    let current = sweep([], { study: study({ state: 'running', job_id: null }), result: null })
    mockApi({ 'GET /api/v1/sweeps/s1': () => json(current) })
    show('/sweeps?study=s1')
    expect(await screen.findByText(/no live progress/)).toBeInTheDocument()
    current = sweep(POINTS)
    expect(await screen.findByText('Best Sharpe 1.20', {}, { timeout: 8_000 })).toBeInTheDocument()
    expect(screen.queryByText(/no live progress/)).not.toBeInTheDocument()
  }, 12_000)

  it('says when the sweep is unknown', async () => {
    const user = userEvent.setup()
    mockApi()
    const router = show('/sweeps?study=nope')
    expect(await screen.findByRole('alert')).toHaveTextContent('There is no sweep nope.')
    await user.click(screen.getByRole('button', { name: 'New sweep' }))
    expect(router.state.location.search).toBe('')
  })
})
