import { QueryClient } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { type ReactNode, useState } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { StudyOut } from '@/api/generated/model'
import { AppProviders } from '@/AppProviders'
import { type AxisDraft, type AxisOption, emptyDraft } from '@/features/validation/axes'
import { AxesForm } from '@/features/validation/AxesForm'
import { BaseRunPicker } from '@/features/validation/BaseRunPicker'
import { StudyList } from '@/features/validation/StudyList'
import { StudyProgress } from '@/features/validation/StudyProgress'
import { TrialCountSentence } from '@/features/validation/TrialCountSentence'

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

/** Answers by URL prefix; the longest matching prefix wins. */
function mockApi(routes: Record<string, () => Response>) {
  const mock = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(async (input) => {
    const url = String(input)
    const key = Object.keys(routes)
      .filter((k) => url.startsWith(k))
      .sort((a, b) => b.length - a.length)[0]
    return key ? routes[key]!() : json({ title: 'Not Found', status: 404 }, 404)
  })
  vi.stubGlobal('fetch', mock)
  return mock
}

const show = (node: ReactNode) =>
  render(
    <AppProviders client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>{node}</MemoryRouter>
    </AppProviders>,
  )

afterEach(() => vi.unstubAllGlobals())

const option = (name: string, group: string, kind: AxisOption['spec']['kind'] = 'integer'): AxisOption => ({
  path: `params.${name}`,
  label: name,
  group,
  current: 50,
  spec: { name, label: name, kind, options: [], nullable: false, minimum: 2, maximum: 250 },
})
const OPTIONS = [option('fast', 'SMA cross'), option('slow', 'SMA cross'), option('flag', 'Overlay: Gate', 'boolean')]

function Form({ initial, errors }: { initial: AxisDraft[]; errors?: Record<number, string> }) {
  const [drafts, setDrafts] = useState(initial)
  return <AxesForm options={OPTIONS} drafts={drafts} onChange={setDrafts} maxAxes={2} errors={errors} />
}

describe('AxesForm', () => {
  it('adds an axis, blocks a used parameter, previews values and removes', async () => {
    const user = userEvent.setup()
    show(<Form initial={[emptyDraft(OPTIONS[0])]} />)
    expect(screen.getByText(/Current value 50 · Range 2 – 250/)).toBeInTheDocument()
    await user.type(screen.getByLabelText('Values of axis 1, comma-separated'), '5, 10')
    expect(screen.getByText('2 values: 5 · 10')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Add a parameter' }))
    expect(screen.getByRole('button', { name: 'Add a parameter' })).toBeDisabled()
    await user.click(screen.getByLabelText('Parameter 2'))
    expect(screen.getByRole('option', { name: 'fast' })).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByText('Overlay: Gate')).toBeInTheDocument()
    await user.click(screen.getByRole('option', { name: 'flag' }))
    await user.click(screen.getByRole('checkbox', { name: 'false' }))
    await user.click(screen.getByRole('checkbox', { name: 'true' }))
    expect(screen.getByText('2 values: true · false')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Remove axis 1' }))
    expect(screen.queryByText('2 values: 5 · 10')).not.toBeInTheDocument()
  })

  it('takes a range', async () => {
    const user = userEvent.setup()
    show(<Form initial={[emptyDraft(OPTIONS[0])]} />)
    await user.click(screen.getByRole('button', { name: 'Range' }))
    await user.type(screen.getByLabelText('From (axis 1)'), '10')
    await user.type(screen.getByLabelText('To (axis 1)'), '30')
    await user.type(screen.getByLabelText('Step (axis 1)'), '10')
    expect(screen.getByText('3 values: 10 · 20 · 30')).toBeInTheDocument()
  })

  it('shows client and server errors at their own axis', async () => {
    const user = userEvent.setup()
    show(<Form initial={[emptyDraft(OPTIONS[0]), emptyDraft(OPTIONS[1])]} errors={{ 1: 'slow is refused' }} />)
    const second = screen.getByLabelText('Values of axis 2, comma-separated')
    expect(second).toHaveAttribute('aria-invalid', 'true')
    expect(second).toHaveAccessibleDescription(/slow is refused/)
    const first = screen.getByLabelText('Values of axis 1, comma-separated')
    expect(first).not.toHaveAttribute('aria-invalid')
    await user.type(first, '1')
    expect(first).toHaveAccessibleDescription(/at least 2/)
    expect(within(screen.getAllByRole('group', { name: /^Axis/ })[1]!).getByRole('alert')).toHaveTextContent('slow is refused')
  })
})

describe('TrialCountSentence', () => {
  it('says what is added and what the family holds', async () => {
    mockApi({ '/api/v1/trials/': () => json({ trial_count: 12 }) })
    show(<TrialCountSentence points={24} family="sma_cross:fake" />)
    expect(screen.getByText(/loading the current count/)).toBeInTheDocument()
    expect(await screen.findByText('Adds 24 trials to this family (now 12).')).toBeInTheDocument()
  })

  it('handles one trial, an error and an unknown family', async () => {
    mockApi({})
    show(
      <>
        <TrialCountSentence points={1} family="f" />
        <TrialCountSentence points={3} family={null} />
      </>,
    )
    expect(await screen.findByText('Adds 1 trial to this family (current count unavailable).')).toBeInTheDocument()
    expect(screen.getByText('Adds 3 trials to its research family.')).toBeInTheDocument()
  })
})

const summary = (run_id: string) => ({ run_id, strategy: 'sma_cross', universe: 'fake v1', symbols: 2, first_session: '2015-01-02', last_session: '2024-12-31' })
const runs = (...items: unknown[]) => () => json({ total: items.length, items })

describe('BaseRunPicker', () => {
  const NEW = 'r-20261201-000000-aaaaaa'
  const OLD = 'r-20200101-000000-bbbbbb'

  it('preselects a recent run', async () => {
    mockApi({ '/api/v1/runs?': runs(summary(NEW)) })
    show(<BaseRunPicker runId={NEW} onSelect={() => {}} />)
    expect(await screen.findByRole('combobox', { name: 'Base run' })).toHaveTextContent('sma_cross · fake v1 · 2015-01-02 to 2024-12-31 · aaaaaa')
  })

  it('selects a run and shows an older one from its detail', async () => {
    const user = userEvent.setup()
    const onSelect = vi.fn<(id: string) => void>()
    const detail = { run_id: OLD, config: { strategy: 'stack', sleeves: [{ strategy: 'sma_cross' }] }, universe: null, symbols: ['A'], first_session: '2010-01-04', last_session: '2012-01-03' }
    mockApi({ '/api/v1/runs?': runs(summary(NEW)), [`/api/v1/runs/${OLD}`]: () => json(detail) })
    show(<BaseRunPicker runId={OLD} onSelect={onSelect} />)
    expect(await screen.findByText(/stack of sma_cross · 1 symbol\(s\).*bbbbbb/)).toBeInTheDocument()
    await user.click(screen.getByRole('combobox'))
    await user.click(screen.getByRole('option', { name: /aaaaaa/ }))
    expect(onSelect).toHaveBeenCalledWith(NEW)
  })

  it('says when the run is unknown', async () => {
    mockApi({ '/api/v1/runs?': runs(summary(NEW)) })
    show(<BaseRunPicker runId="r-nope" onSelect={() => {}} />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Run r-nope was not found')
  })

  it('points to the Lab without runs, and reports a failed load', async () => {
    mockApi({ '/api/v1/runs?': runs() })
    const { unmount } = show(<BaseRunPicker runId={null} onSelect={() => {}} />)
    expect(await screen.findByRole('link', { name: 'Build one in the Lab' })).toHaveAttribute('href', '/lab')
    unmount()
    mockApi({})
    show(<BaseRunPicker runId={null} onSelect={() => {}} />)
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be loaded')
  })
})

const study = (extra: Partial<StudyOut> = {}): StudyOut => ({
  study_id: 's1',
  kind: 'sweep',
  state: 'succeeded',
  created_at: '2026-12-20T10:00:00Z',
  finished_at: null,
  job_id: 'j1',
  base_run_id: 'r1',
  research_family: 'f',
  label: 'First study',
  post_vault: false,
  error: null,
  ...extra,
})

describe('StudyList', () => {
  it('lists studies with state and badge and selects one', async () => {
    const user = userEvent.setup()
    const onSelect = vi.fn<(id: string) => void>()
    mockApi({ '/api/v1/validation/studies': () => json([study({ study_id: 's2', label: 'Second', state: 'failed', post_vault: true }), study()]) })
    show(<StudyList kind="sweep" selectedId="s1" onSelect={onSelect} />)
    const [second, first] = await screen.findAllByRole('button')
    expect(second).toHaveTextContent(/Second.*Failed.*post-vault/)
    expect(first).toHaveAttribute('aria-current', 'true')
    await user.click(second!)
    expect(onSelect).toHaveBeenCalledWith('s2')
  })

  it('says when there are none', async () => {
    mockApi({ '/api/v1/validation/studies': () => json([]) })
    show(<StudyList kind="sweep" selectedId={null} onSelect={() => {}} />)
    expect(await screen.findByText('No earlier studies.')).toBeInTheDocument()
  })
})

describe('StudyProgress', () => {
  it('shows live progress and cancels', async () => {
    const user = userEvent.setup()
    const job = { id: 'j1', kind: 'sweep', title: 'Sweep', state: 'running', progress: 0.5, events: [], cancel_requested: false, result: null, error: null }
    const mock = mockApi({ '/api/v1/jobs/j1': () => json(job), '/api/v1/jobs/j1/cancel': () => json(job) })
    show(<StudyProgress study={study({ state: 'running' })} />)
    expect(await screen.findByRole('progressbar', { name: 'Job progress' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(mock.mock.calls.some(([url, init]) => String(url).endsWith('/j1/cancel') && init?.method === 'POST')).toBe(true)
  })

  it('gives the reason of a failed or cancelled study', () => {
    show(
      <>
        <StudyProgress study={study({ state: 'failed', error: 'boom', job_id: null })} />
        <StudyProgress study={study({ state: 'cancelled' })} />
      </>,
    )
    expect(screen.getByText('This study failed: boom')).toBeInTheDocument()
    expect(screen.getByText(/was cancelled before it finished/)).toBeInTheDocument()
  })

  it('handles a study without a job', () => {
    show(<StudyProgress study={study({ state: 'queued', job_id: null })} />)
    expect(screen.getByRole('status')).toHaveTextContent('Queued: no live progress')
  })
})
