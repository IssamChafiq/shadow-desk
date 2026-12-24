import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { SettingsResponse } from '@/api/generated/model'
import { SettingsPage } from '@/pages/SettingsPage'
import { THEME_STORAGE_KEY, setTheme } from '@/lib/theme'

const NOTE = 'Cost defaults apply to new runs and new paper accounts only.'

function fakeSettings(): SettingsResponse {
  return {
    schedule: { timezone: 'Europe/Paris', us_session_run_time: '23:15', euronext_session_run_time: '18:30' },
    costs: {
      commission_bps: 5,
      commission_min_usd: 1,
      half_spread_bps: 2,
      impact_k: 0,
      rebalance_band: 0.02,
      borrow_cost_bps_per_year: 50,
    },
    features: { ai: false, experimental_strategies: true },
    vault: { start: null, end: null },
    sources: {
      'schedule.timezone': 'default',
      'costs.commission_bps': 'file',
      'costs.half_spread_bps': 'override',
    },
    notes: [NOTE],
  }
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
type FetchFn = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>
let fetchMock: ReturnType<typeof vi.fn<FetchFn>>
let server: SettingsResponse
let rejection: unknown

const puts = () => fetchMock.mock.calls.filter(([, init]) => init?.method === 'PUT').map(([, init]) => JSON.parse(String(init?.body)))

beforeEach(() => {
  localStorage.clear()
  setTheme('dark')
  server = fakeSettings()
  rejection = null
  fetchMock = vi.fn<FetchFn>(async (_input, init) => {
    if (init?.method !== 'PUT') return json(server)
    if (rejection) return json(rejection, 422)
    server = { ...server, ...JSON.parse(String(init.body)) }
    return json(server)
  })
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <SettingsPage />
    </QueryClientProvider>,
  )
}

const region = async (name: string) => within(await screen.findByRole('region', { name }))

describe('Settings page', () => {
  it('shows every value with its unit and source, and the frozen-costs note', async () => {
    renderPage()
    const costs = await region('Cost defaults')
    expect(costs.getByLabelText('Commission')).toHaveValue(5)
    expect(costs.getByLabelText('Commission')).toHaveAccessibleDescription('Basis points of traded notional (5 bps = 0.05 %) File')
    expect(costs.getByLabelText('Half spread')).toHaveAccessibleDescription(/Override$/)
    expect(costs.getAllByRole('spinbutton')).toHaveLength(6)
    expect(costs.getByText(NOTE)).toBeInTheDocument()
    const schedule = await region('Schedule')
    expect(schedule.getByLabelText('Time zone')).toHaveValue('Europe/Paris')
    expect(schedule.getByLabelText('Time zone')).toHaveAccessibleDescription(/Default$/)
    expect(schedule.getByLabelText('US session run time')).toHaveValue('23:15')
    expect(schedule.getByLabelText('Euronext session run time')).toHaveValue('18:30')
    const features = await region('Feature flags')
    expect(features.getByRole('checkbox', { name: 'AI features' })).not.toBeChecked()
    expect(features.getByRole('checkbox', { name: 'Experimental strategies' })).toBeChecked()
  })

  it('sends the full section on save, keeping values changed elsewhere', async () => {
    const user = userEvent.setup()
    renderPage()
    const costs = await region('Cost defaults')
    const save = costs.getByRole('button', { name: 'Save cost defaults' })
    expect(save).toBeDisabled()
    const commission = costs.getByLabelText('Commission')
    await user.clear(commission)
    await user.type(commission, '7.5')
    // Another tab changes a neighbouring field after this page loaded.
    server.costs.impact_k = 0.3
    await user.click(save)
    await vi.waitFor(() => expect(save).toBeDisabled())
    await vi.waitFor(() => expect(costs.getByLabelText('Market impact coefficient')).toHaveValue(0.3))
    expect(puts()).toEqual([{ costs: { ...fakeSettings().costs, commission_bps: 7.5, impact_k: 0.3 } }])
    expect(commission).toHaveValue(7.5)
  })

  it('sends both flags when one is toggled', async () => {
    const user = userEvent.setup()
    renderPage()
    const features = await region('Feature flags')
    await user.click(features.getByRole('checkbox', { name: 'AI features' }))
    await user.click(features.getByRole('button', { name: 'Save feature flags' }))
    await vi.waitFor(() => expect(puts()).toEqual([{ features: { ai: true, experimental_strategies: true } }]))
  })

  it('puts 422 problems next to their field and keeps the input', async () => {
    const user = userEvent.setup()
    rejection = {
      title: 'Validation failed',
      status: 422,
      errors: [{ loc: ['body', 'schedule', 'timezone'], msg: 'Value error, unknown IANA time zone: Nope', type: 'value_error' }],
    }
    renderPage()
    const schedule = await region('Schedule')
    const zone = schedule.getByLabelText('Time zone')
    await user.clear(zone)
    await user.type(zone, 'Nope')
    await user.click(schedule.getByRole('button', { name: 'Save schedule' }))
    expect(await schedule.findByText('unknown IANA time zone: Nope')).toBeInTheDocument()
    expect(zone).toHaveAttribute('aria-invalid', 'true')
    expect(zone).toHaveValue('Nope')
  })

  it('sends a blank number as null, never as zero', async () => {
    const user = userEvent.setup()
    renderPage()
    const costs = await region('Cost defaults')
    await user.clear(costs.getByLabelText('Commission'))
    await user.click(costs.getByRole('button', { name: 'Save cost defaults' }))
    await vi.waitFor(() => expect(puts()).toHaveLength(1))
    expect(puts()[0].costs.commission_bps).toBeNull()
  })

  it('switches the theme', async () => {
    const user = userEvent.setup()
    renderPage()
    await user.click(screen.getByRole('combobox', { name: 'Theme' }))
    await user.click(await screen.findByRole('option', { name: 'Light' }))
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe('light')
    expect(document.documentElement).not.toHaveClass('dark')
  })

  it('reports a load failure and still offers the theme', async () => {
    fetchMock.mockImplementation(async () => json({ title: 'Internal Server Error', status: 500, detail: 'boom' }, 500))
    renderPage()
    expect(await screen.findByText('boom')).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Theme' })).toBeInTheDocument()
  })
})
