import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { RunDetail } from '@/api/generated/model'
import { PromoteDialog } from '@/features/runs/PromoteDialog'

// Only the fields the dialog reads; synthetic FAKE* symbols.
function fakeRun(priceBasis: 'adjusted' | 'raw_with_actions', engine?: 'reference' | 'backtrader' | 'nautilus'): RunDetail {
  return {
    run_id: 'r-fake',
    universe: null,
    symbols: ['FAKEA', 'FAKEB'],
    config: { strategy: 'sma_cross', price_basis: priceBasis, engine },
    trials: { family: 'sma_cross:fake', trial_count: 1, dsr: 0.6, expected_max_sharpe: 0.4, post_vault: false },
  } as unknown as RunDetail
}

const json = (body: unknown, status: number) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
type FetchFn = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>
let fetchMock: ReturnType<typeof vi.fn<FetchFn>>

beforeEach(() => {
  // Only the clock is faked, so "today" is fixed and user events still run.
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date(2024, 2, 28, 12))
  fetchMock = vi.fn<FetchFn>(async () => json({ account: { id: 'pa-1', name: 'Trend' }, job_id: null }, 201))
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

function renderDialog(run: RunDetail) {
  const onOpenChange = vi.fn<(open: boolean) => void>()
  const client = new QueryClient()
  const invalidate = vi.spyOn(client, 'invalidateQueries')
  const router = createMemoryRouter([
    { path: '/', element: <PromoteDialog run={run} open onOpenChange={onOpenChange} /> },
    { path: '/paper-accounts', element: <p>accounts page</p> },
  ])
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return { router, onOpenChange, invalidate }
}

const sentBody = () => JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body)) as Record<string, unknown>

describe('PromoteDialog', () => {
  it('has defaults and sends a raw run without a basis override', async () => {
    const user = userEvent.setup()
    const { router, onOpenChange, invalidate } = renderDialog(fakeRun('raw_with_actions'))
    expect(screen.getByLabelText('Name')).toHaveValue('sma_cross on FAKEA, FAKEB')
    expect(screen.getByLabelText('Colour')).toHaveValue('#4f46e5')
    expect(screen.getByLabelText('Inception date')).toHaveValue('2024-03-28')
    expect(screen.getByLabelText('Capital')).toHaveValue(100000)
    expect(screen.queryByText('Price basis changes')).not.toBeInTheDocument()
    expect(screen.queryByText('Backfill')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Create account' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/paper-accounts'))
    expect(sentBody()).toEqual({ name: 'sma_cross on FAKEA, FAKEB', colour: '#4f46e5', inception_date: '2024-03-28', initial_capital: 100000, run_id: 'r-fake' })
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['/api/v1/paper-accounts'] })
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('warns about an adjusted run and a past inception date, and asks for the raw basis', async () => {
    const user = userEvent.setup()
    renderDialog(fakeRun('adjusted'))
    expect(screen.getByText(/trades raw prices with corporate actions/)).toBeInTheDocument()
    const inception = screen.getByLabelText('Inception date')
    await user.clear(inception)
    await user.type(inception, '2024-03-15')
    expect(screen.getByText(/marked as backfilled, not live/)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Create account' }))
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    expect(sentBody()).toMatchObject({ run_id: 'r-fake', price_basis: 'raw_with_actions', inception_date: '2024-03-15' })
  })

  it.each([
    ['backtrader', 'Backtrader'],
    ['nautilus', 'NautilusTrader'],
  ] as const)('says that a %s run is traded on the reference engine', async (engine, label) => {
    fetchMock.mockImplementation(async () => json({ engines: [{ name: engine, label }] }, 200))
    renderDialog(fakeRun('adjusted', engine))
    expect(
      await screen.findByText(`Paper sessions run on the reference engine. This run used ${label}, so results can differ slightly.`),
    ).toBeInTheDocument()
  })

  it('has no engine notice for a reference run', () => {
    renderDialog(fakeRun('adjusted', 'reference'))
    expect(screen.queryByText(/Paper sessions run on the reference engine/)).not.toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('shows a 422 in the dialog and keeps the input', async () => {
    fetchMock.mockImplementation(async () =>
      json(
        {
          title: 'Invalid request',
          status: 422,
          errors: [
            { loc: ['body', 'initial_capital'], msg: 'Input should be greater than 0', type: 'greater_than' },
            { loc: ['body', 'run_id'], msg: 'one calendar per account', type: 'value_error' },
          ],
        },
        422,
      ),
    )
    const user = userEvent.setup()
    const { router, onOpenChange } = renderDialog(fakeRun('raw_with_actions'))
    const name = screen.getByLabelText('Name')
    await user.clear(name)
    await user.type(name, 'Mine')
    await user.click(screen.getByRole('button', { name: 'Create account' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('run_id: one calendar per account')
    expect(screen.getByText('Input should be greater than 0')).toBeInTheDocument()
    expect(name).toHaveValue('Mine')
    expect(router.state.location.pathname).toBe('/')
    expect(onOpenChange).not.toHaveBeenCalled()
  })
})
