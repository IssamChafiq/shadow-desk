import { QueryClient } from '@tanstack/react-query'
import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AppProviders } from '@/AppProviders'
import { NAV_SECTIONS } from '@/lib/nav'
import { THEME_STORAGE_KEY, applyTheme, getStoredTheme } from '@/lib/theme'
import { routes } from '@/routes'

const HEALTH = {
  status: 'ok',
  app_version: '0.1.0',
  python_version: '3.12.16',
  git_commit: 'abc123def456',
  paper_only: true,
  latest_session: null,
  worker_online: true,
  queued_jobs: 0,
  running_jobs: 0,
}

function renderApp(path = '/') {
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <AppProviders client={client}>
      <RouterProvider router={router} />
    </AppProviders>,
  )
  return router
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

/** Minimal offline API: health, an empty universe list and an empty store. */
function mockFetchOk() {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.startsWith('/api/v1/health')) return json(HEALTH)
      if (url.startsWith('/api/v1/universes')) return json([])
      if (url.startsWith('/api/v1/data/symbols')) return json({ universe: null, latest_session: null, items: [] })
      if (url.startsWith('/api/v1/jobs')) return json([])
      if (url === '/api/v1/runs' || url.startsWith('/api/v1/runs?')) return json({ total: 0, items: [] })
      return json({ title: 'Not Found', status: 404 }, 404)
    }),
  )
}

beforeEach(() => {
  localStorage.clear()
  applyTheme(getStoredTheme())
  mockFetchOk()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('app shell', () => {
  it('renders the layout with Today as the landing page', async () => {
    renderApp('/')
    expect(await screen.findByRole('heading', { level: 1, name: 'Today' })).toBeInTheDocument()
    expect(screen.getByRole('navigation', { name: 'Main' })).toBeInTheDocument()
    expect(screen.getByText('Paper only')).toBeInTheDocument()
  })

  it.each(NAV_SECTIONS.flatMap((s) => s.items))('navigates to $label from the sidebar', async (item) => {
    const user = userEvent.setup()
    const router = renderApp(item.to === '/' ? '/lab' : '/')
    const nav = await screen.findByRole('navigation', { name: 'Main' })
    await user.click(within(nav).getByRole('link', { name: item.label }))
    // Research pages are lazy chunks (echarts is large to load in jsdom).
    expect(await screen.findByRole('heading', { level: 1, name: item.label }, { timeout: 10_000 })).toBeInTheDocument()
    expect(router.state.location.pathname).toBe(item.to)
  })

  it('renders run detail and not-found routes', async () => {
    renderApp('/runs/42')
    expect(await screen.findByText('Run not found')).toBeInTheDocument()
  })

  it('shows a designed not-found page for unknown paths', async () => {
    renderApp('/nope')
    expect(await screen.findByText('Page not found')).toBeInTheDocument()
  })
})

describe('theme', () => {
  it('defaults to dark and toggles to light, persisting the choice', async () => {
    const user = userEvent.setup()
    renderApp('/')
    expect(document.documentElement).toHaveClass('dark')
    await user.click(screen.getByRole('button', { name: 'Switch to light theme' }))
    expect(document.documentElement).not.toHaveClass('dark')
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe('light')
    await user.click(screen.getByRole('button', { name: 'Switch to dark theme' }))
    expect(document.documentElement).toHaveClass('dark')
  })
})

describe('keyboard shortcuts', () => {
  it('opens the shortcut help with ?', async () => {
    const user = userEvent.setup()
    renderApp('/')
    await user.keyboard('?')
    expect(await screen.findByRole('dialog', { name: 'Keyboard shortcuts' })).toBeInTheDocument()
  })

  it('navigates with g l and g t', async () => {
    const user = userEvent.setup()
    const router = renderApp('/')
    await user.keyboard('gl')
    expect(router.state.location.pathname).toBe('/lab')
    await user.keyboard('gt')
    expect(router.state.location.pathname).toBe('/')
  })

  it('ignores shortcuts while typing in a text field', async () => {
    const user = userEvent.setup()
    const router = renderApp('/')
    const input = document.createElement('input')
    document.body.append(input)
    input.focus()
    await user.keyboard('gl')
    expect(router.state.location.pathname).toBe('/')
    input.remove()
  })
})

describe('API health indicator', () => {
  it('shows online when the API answers', async () => {
    renderApp('/')
    expect(await screen.findByText('API online')).toBeInTheDocument()
  })

  it('shows offline when the API is unreachable', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(new TypeError('Failed to fetch'))))
    renderApp('/')
    expect(await screen.findByText('API offline')).toBeInTheDocument()
  })

  it('calls the generated client on the versioned health route', async () => {
    renderApp('/')
    await act(async () => {
      await screen.findByText('API online')
    })
    const fetchMock = vi.mocked(fetch)
    expect(fetchMock.mock.calls.map(([url]) => String(url))).toContain('/api/v1/health')
  })
})
