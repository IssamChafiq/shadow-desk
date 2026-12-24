import { QueryClient } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { RobustnessOut, RobustnessResult, RunDetail, SensitivityPoint, StudyOut } from '@/api/generated/model'
import { AppProviders } from '@/AppProviders'
import { RobustnessTab } from '@/features/robustness/RobustnessTab'

vi.mock('@/components/charts/EChart', () => ({ EChart: ({ label }: { label: string }) => <div role="img" aria-label={label} /> }))

const RUN = { run_id: 'r-1', last_session: '2023-12-29', assumptions: { trial_count: 3 } } as unknown as RunDetail
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

const study = (extra: Partial<StudyOut> = {}): StudyOut => ({
  study_id: 's1',
  kind: 'robustness',
  state: 'succeeded',
  created_at: '2026-12-20T10:00:00Z',
  finished_at: null,
  job_id: 'j1',
  base_run_id: 'r-1',
  research_family: 'sma_cross:fake',
  label: 'Robustness',
  post_vault: false,
  error: null,
  ...extra,
})

const point = (extra: Partial<SensitivityPoint>): SensitivityPoint => ({
  factor: null,
  shift: null,
  start: '2016-01-04',
  sharpe: 0.6,
  cagr: 0.07,
  max_drawdown: -0.2,
  error: null,
  ...extra,
})

const RESULT: RobustnessResult = {
  bootstrap: {
    cagr: { estimate: 0.05, low: -0.01, high: 0.11 },
    sharpe: { estimate: 0.53, low: -0.1, high: 1.2 },
    max_drawdown: { estimate: -0.25, low: -0.4, high: -0.15 },
    confidence: 0.95,
    paths: 1000,
    block_length: 6,
  },
  costs: [point({ factor: 0, sharpe: 0.7 }), point({ factor: 1 }), point({ factor: 2, sharpe: 0.5 }), point({ factor: 3, sharpe: 0.4 })],
  starts: [point({ shift: 0 }), point({ shift: 20, start: '2016-02-01', sharpe: 0.41 })],
  common_start: '2016-03-30',
  warnings: [],
}

const out = (result: Partial<RobustnessResult> = {}): RobustnessOut => ({
  study: study(),
  request: { run_id: 'r-1' },
  trials: { family: 'sma_cross:fake', trial_count: 3, dsr: 0.6, expected_max_sharpe: 0.4, post_vault: false },
  result: { ...RESULT, ...result },
})

/** Answers by method and URL (without query); unknown ones are 404. */
function mockApi(routes: Record<string, () => Response> = {}) {
  const mock = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(async (input, init) => {
    const key = `${init?.method ?? 'GET'} ${String(input).split('?')[0]}`
    return routes[key]?.() ?? json({ title: 'Not Found', status: 404 }, 404)
  })
  vi.stubGlobal('fetch', mock)
  vi.stubGlobal('EventSource', undefined)
  return mock
}

const listed = (...studies: StudyOut[]) => ({ 'GET /api/v1/validation/studies': () => json(studies) })
const report = (result: Partial<RobustnessResult> = {}) => ({ ...listed(study()), 'GET /api/v1/validation/s1': () => json(out(result)) })

function show() {
  const router = createMemoryRouter([{ path: '/', element: <RobustnessTab run={RUN} /> }])
  render(
    <AppProviders client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <RouterProvider router={router} />
    </AppProviders>,
  )
}

afterEach(() => vi.unstubAllGlobals())

const region = (name: string) => screen.findByRole('region', { name })

describe('RobustnessTab', () => {
  it('starts an analysis from the empty state and shows its progress', async () => {
    const user = userEvent.setup()
    const studies: StudyOut[] = []
    const job = { id: 'j1', kind: 'robustness', title: 'Robustness', state: 'running', progress: 0.5, events: [], cancel_requested: false, result: null, error: null }
    const mock = mockApi({
      'GET /api/v1/validation/studies': () => json(studies),
      'GET /api/v1/jobs/j1': () => json(job),
      'POST /api/v1/validation/bootstrap': () => {
        studies.push(study({ state: 'running' }))
        return json({ study_id: 's1', job_id: 'j1', state: 'queued' }, 202)
      },
    })
    show()
    await user.click(await screen.findByRole('button', { name: 'Compute robustness' }))
    expect(await screen.findByRole('progressbar', { name: 'Job progress' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Compute/ })).not.toBeInTheDocument()
    const post = mock.mock.calls.find(([, init]) => init?.method === 'POST')!
    expect(JSON.parse(String(post[1]!.body))).toEqual({ run_id: 'r-1' })
    expect(String(mock.mock.calls[0]![0])).toContain('kind=robustness&run_id=r-1&limit=20')
  })

  it('shows the message of a refusal', async () => {
    const user = userEvent.setup()
    mockApi({
      ...listed(),
      'POST /api/v1/validation/bootstrap': () =>
        json({ title: 'Invalid', status: 422, errors: [{ loc: ['body', 'end'], msg: 'The vault is locked', type: 'value_error' }] }, 422),
    })
    show()
    await user.click(await screen.findByRole('button', { name: 'Compute robustness' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The vault is locked')
  })

  it('reports the intervals, the costs and the start dates', async () => {
    mockApi(report())
    show()
    const bootstrap = await region('Bootstrap')
    const table = within(bootstrap).getByRole('table', { name: 'Bootstrap intervals' })
    expect(table).toHaveTextContent('-0.10 to 1.20')
    expect(table).toHaveTextContent('+5.00 %')
    expect(within(table).getByText('3 trials · DSR 60 %')).toBeInTheDocument()
    expect(
      within(table).getByRole('img', { name: 'Sharpe: estimate 0.53, 95 % interval -0.10 to 1.20' }),
    ).toBeInTheDocument()
    expect(bootstrap).toHaveTextContent('it could be luck. Here the Sharpe and CAGR intervals contain zero.')
    const costs = await region('Cost sensitivity')
    expect(costs).toHaveTextContent('multiplied by 0 to 3')
    expect(within(costs).getByText('1× (as run)')).toBeInTheDocument()
    expect(within(costs).getByRole('img', { name: 'Sharpe by cost factor' })).toBeInTheDocument()
    const starts = await region('Start-date sensitivity')
    expect(starts).toHaveTextContent(
      'Sharpe ranges from 0.41 (start 2016-02-01, 20 sessions later) to 0.60 (start 2016-01-04, the original start).',
    )
    expect(starts).toHaveTextContent('2016-03-30 to 2023-12-29')
    expect(within(starts).getByRole('table', { name: 'Start-date sensitivity', hidden: true })).toBeInTheDocument()
    expect(screen.getByText(/are not trials/)).toBeInTheDocument()
    expect(screen.queryByText('Warnings')).not.toBeInTheDocument()
    expect(screen.queryByText(/earlier analysis/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Compute again' })).toBeEnabled()
  })

  it('says what is missing and shows the warnings', async () => {
    mockApi(report({ bootstrap: null, costs: [], starts: [], common_start: null, warnings: ['No bootstrap intervals: a flat account'] }))
    show()
    expect(await region('Bootstrap')).toHaveTextContent('No bootstrap intervals for this run')
    expect(await region('Cost sensitivity')).toHaveTextContent('could not be computed')
    expect(await region('Start-date sensitivity')).toHaveTextContent('was not computed')
    expect(screen.getByText('Warnings')).toBeInTheDocument()
    expect(screen.getByText('No bootstrap intervals: a flat account')).toBeInTheDocument()
  })

  it('shows why a single point has no figures', async () => {
    const none = { sharpe: null, cagr: null, max_drawdown: null }
    mockApi(
      report({
        costs: [point({ factor: 1 }), point({ factor: 3, ...none, error: 'Three times is not allowed' })],
        starts: [point({ shift: 0 }), point({ shift: 5, start: '2016-01-11', ...none, error: 'the account lost everything' })],
      }),
    )
    show()
    expect(within(await region('Cost sensitivity')).getByText('Three times is not allowed')).toHaveAttribute('colspan', '3')
    const list = within(await region('Start-date sensitivity')).getByRole('list', { name: 'Start dates without figures' })
    expect(list).toHaveTextContent('2016-01-11 (5 sessions later): the account lost everything')
  })

  it('keeps an earlier report under a failed analysis', async () => {
    mockApi({
      ...report(),
      ...listed(study({ study_id: 's2', state: 'failed', error: 'Boom' }), study()),
    })
    show()
    expect(await screen.findByText(/This study failed: Boom/)).toBeInTheDocument()
    expect(screen.getByText(/from an earlier analysis/)).toBeInTheDocument()
    expect(await region('Bootstrap')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Compute again' })).toBeEnabled()
  })

  it('tells a load error apart from having no analysis', async () => {
    mockApi()
    show()
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be loaded')
    expect(screen.queryByRole('button', { name: /Compute/ })).not.toBeInTheDocument()
  })
})
