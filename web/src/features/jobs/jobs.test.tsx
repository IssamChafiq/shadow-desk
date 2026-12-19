import { QueryClient } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { JobEvent, JobRecord } from '@/api/generated/model'
import { AppProviders } from '@/AppProviders'
import { JobCard } from '@/features/jobs/JobCard'
import { applyJobEvent } from '@/features/jobs/useJobStream'
import { routes } from '@/routes'

type FetchFn = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>
type Route = (url: string, init?: RequestInit) => Response | undefined

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

/** A finished SSE body: one `event`/`id`/`data` block per job event. */
function sse(events: JobEvent[]) {
  const text = events.map((e) => `event: ${e.type}\nid: ${e.id}\ndata: ${JSON.stringify(e)}\n\n`).join('')
  return new Response(text, { status: 200, headers: { 'content-type': 'text/event-stream' } })
}

const HEALTH = { status: 'ok', app_version: '0', python_version: '3.12', git_commit: null, paper_only: true, worker_online: true }

function event(id: number, message: string, extra: Partial<JobEvent> = {}): JobEvent {
  return { id, type: 'log', level: 'info', at: '2026-12-19T10:00:00Z', message, ...extra }
}

function jobRecord(extra: Partial<JobRecord> = {}): JobRecord {
  return {
    id: 'j1',
    kind: 'backtest',
    lane: 'compute',
    title: 'Backtest sma_cross',
    state: 'running',
    progress: 0.1,
    created_at: '2026-12-19T10:00:00Z',
    started_at: '2026-12-19T10:00:00Z',
    finished_at: null,
    cancel_requested: false,
    events: [event(1, 'Started')],
    result: null,
    error: null,
    ...extra,
  }
}

let fetchMock: ReturnType<typeof vi.fn<FetchFn>>
function mockApi(route: Route) {
  fetchMock = vi.fn<FetchFn>(async (input, init) => {
    const url = String(input)
    const answer = route(url, init)
    if (answer) return answer
    if (url.startsWith('/api/v1/health')) return json(HEALTH)
    if (url.startsWith('/api/v1/jobs?')) return json([])
    if (url.startsWith('/api/v1/runs')) return json({ total: 0, items: [] })
    return json({ title: 'Not Found', status: 404 }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
}

const newClient = () => new QueryClient({ defaultOptions: { queries: { retry: false } } })

function renderCard(jobId = 'j1') {
  const router = createMemoryRouter([{ path: '/', element: <JobCard jobId={jobId} /> }])
  render(
    <AppProviders client={newClient()}>
      <RouterProvider router={router} />
    </AppProviders>,
  )
}

function renderApp(path = '/') {
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  render(
    <AppProviders client={newClient()}>
      <RouterProvider router={router} />
    </AppProviders>,
  )
}

beforeEach(() => {
  sessionStorage.clear()
  localStorage.clear()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('applyJobEvent', () => {
  it('appends the event and takes its progress and state', () => {
    const next = applyJobEvent(jobRecord(), event(2, 'Half way', { type: 'progress', progress: 0.5 }))
    expect(next.events?.map((e) => e.id)).toEqual([1, 2])
    expect(next.progress).toBe(0.5)
    expect(next.state).toBe('running')
    const done = applyJobEvent(next, event(3, 'Finished', { type: 'state', state: 'succeeded', progress: 1 }))
    expect(done.state).toBe('succeeded')
    expect(done.progress).toBe(1)
  })

  it('ignores events replayed after a reconnect', () => {
    const job = jobRecord()
    expect(applyJobEvent(job, event(1, 'Started'))).toBe(job)
  })
})

describe('JobCard with the event stream', () => {
  it('streams events after the snapshot and refetches the final record', async () => {
    let finished = false
    mockApi((url) => {
      if (url.startsWith('/api/v1/jobs/j1/events')) {
        finished = true
        return sse([
          event(2, 'SPY 2007–2026 simulated', { type: 'progress', progress: 0.6 }),
          event(3, 'Finished', { type: 'state', state: 'succeeded', progress: 1 }),
        ])
      }
      if (url === '/api/v1/jobs/j1') {
        return json(
          finished
            ? jobRecord({ state: 'succeeded', progress: 1, result: { run_id: 'r42' }, events: [event(1, 'Started'), event(2, 'SPY 2007–2026 simulated'), event(3, 'Finished')] })
            : jobRecord(),
        )
      }
      return undefined
    })
    renderCard()
    expect(await screen.findByText('SPY 2007–2026 simulated')).toBeInTheDocument()
    expect(await screen.findByRole('link', { name: 'Open run' })).toHaveAttribute('href', '/runs/r42')
    const streamCall = fetchMock.mock.calls.find(([url]) => String(url).includes('/events'))
    expect(String(streamCall?.[0])).toBe('/api/v1/jobs/j1/events?after=1')
    expect(new Headers(streamCall?.[1]?.headers).get('accept')).toBe('text/event-stream')
  })

  it('falls back to polling when the stream is unavailable', async () => {
    let polls = 0
    mockApi((url) => {
      if (url.startsWith('/api/v1/jobs/j1/events')) return json({ title: 'Not Found', status: 404 }, 404)
      if (url === '/api/v1/jobs/j1') {
        polls += 1
        return json(polls === 1 ? jobRecord() : jobRecord({ events: [event(1, 'Started'), event(2, 'Polled line')] }))
      }
      return undefined
    })
    renderCard()
    expect(await screen.findByText(/Live stream unavailable/)).toBeInTheDocument()
    expect(await screen.findByText('Polled line', {}, { timeout: 3000 })).toBeInTheDocument()
  })

  it('cancels a running job', async () => {
    const user = userEvent.setup()
    mockApi((url, init) => {
      if (url.startsWith('/api/v1/jobs/j1/events')) return sse([])
      if (url === '/api/v1/jobs/j1/cancel' && init?.method === 'POST') return json(jobRecord({ cancel_requested: true }))
      if (url === '/api/v1/jobs/j1') return json(jobRecord())
      return undefined
    })
    renderCard()
    await user.click(await screen.findByRole('button', { name: 'Cancel' }))
    expect(fetchMock.mock.calls.some(([url, init]) => String(url) === '/api/v1/jobs/j1/cancel' && init?.method === 'POST')).toBe(true)
  })
})

describe('jobs drawer', () => {
  it('shows the active count, live jobs, recent jobs and an offline worker', async () => {
    const user = userEvent.setup()
    const queued = jobRecord({ id: 'j2', title: 'Backtest buy_and_hold', state: 'queued', progress: 0, events: [] })
    const done = jobRecord({ id: 'j3', title: 'Backtest momentum', state: 'succeeded', progress: 1, finished_at: '2026-12-19T09:00:00Z', result: { run_id: 'r7' } })
    mockApi((url) => {
      if (url.startsWith('/api/v1/health')) return json({ ...HEALTH, worker_online: false })
      if (url.startsWith('/api/v1/jobs?')) return json([queued, done])
      if (url.startsWith('/api/v1/jobs/j2/events')) return sse([])
      if (url === '/api/v1/jobs/j2') return json(queued)
      return undefined
    })
    renderApp('/')
    await user.click(await screen.findByRole('button', { name: 'Jobs, 1 active' }))
    const drawer = await screen.findByRole('dialog', { name: 'Jobs' })
    expect(within(drawer).getByText('Worker offline')).toBeInTheDocument()
    expect(await within(drawer).findByLabelText('Job Backtest buy_and_hold')).toBeInTheDocument()
    const recent = within(drawer).getByRole('region', { name: 'Recent jobs' })
    expect(within(recent).getByText('Backtest momentum')).toBeInTheDocument()
    expect(within(recent).getByRole('link', { name: 'Open' })).toHaveAttribute('href', '/runs/r7')
  })
})

describe('completion toast', () => {
  it('announces a job that finishes while the app is open, not older ones', async () => {
    const old = jobRecord({ id: 'j0', title: 'Backtest old', state: 'succeeded', finished_at: '2026-12-18T09:00:00Z' })
    let listed = 0
    mockApi((url) => {
      if (url.startsWith('/api/v1/jobs?')) {
        listed += 1
        const current =
          listed === 1 ? jobRecord() : jobRecord({ state: 'succeeded', progress: 1, finished_at: '2026-12-19T10:01:00Z', result: { run_id: 'r42' } })
        return json([current, old])
      }
      return undefined
    })
    renderApp('/')
    expect(await screen.findByText('Backtest sma_cross finished', {}, { timeout: 4000 })).toBeInTheDocument()
    expect(screen.queryByText('Backtest old finished')).not.toBeInTheDocument()
  })
})
