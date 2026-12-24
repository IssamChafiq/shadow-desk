import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { SettingsResponse, VaultOut } from '@/api/generated/model'
import { VaultSection } from '@/features/vault/VaultSection'
import { formatDateTime } from '@/lib/format'

const SETTINGS = { vault: { start: null, end: null }, sources: {} } as unknown as SettingsResponse
const UNLOCKED_AT = '2026-12-01T10:00:00Z'

afterEach(() => {
  vi.unstubAllGlobals()
})

function renderSection(answer: VaultOut | null) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(JSON.stringify(answer ?? { title: 'Internal Server Error', status: 500 }), { status: answer ? 200 : 500 })),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <VaultSection data={SETTINGS} />
    </QueryClientProvider>,
  )
}

describe('Vault section', () => {
  it('shows a locked period, where it comes from and an empty log', async () => {
    renderSection({ start: '2025-12-17', end: '2026-12-16', locked: true, source: 'first_paper_account', unlocks: [] })
    expect(await screen.findByText('Locked')).toBeInTheDocument()
    expect(screen.getByText('2025-12-17 to 2026-12-16')).toBeInTheDocument()
    expect(screen.getByText(/before your first paper account/)).toBeInTheDocument()
    expect(screen.getByText('The vault has never been unlocked.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Unlock the vault/ })).toBeInTheDocument()
    expect(screen.getByText(/must contain the whole current one.*fresh install/)).toBeInTheDocument()
  })

  it('shows the log of an unlocked vault and offers no second unlock', async () => {
    renderSection({
      start: '2025-12-17',
      end: '2026-12-16',
      locked: false,
      source: 'settings',
      unlocks: [{ unlocked_at: UNLOCKED_AT, period_start: '2025-12-17', period_end: '2026-12-16', reason: 'Final test of the stack' }],
    })
    expect(await screen.findByText('Unlocked')).toBeInTheDocument()
    const entry = screen.getByRole('listitem')
    expect(entry).toHaveTextContent(formatDateTime(UNLOCKED_AT))
    expect(entry).toHaveTextContent('period 2025-12-17 to 2026-12-16')
    expect(entry).toHaveTextContent('Final test of the stack')
    expect(screen.queryByRole('button', { name: /Unlock the vault/ })).not.toBeInTheDocument()
    expect(screen.getByText(/any period is accepted/)).toBeInTheDocument()
  })

  it('says when the state cannot be loaded', async () => {
    renderSection(null)
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be loaded')
    expect(screen.queryByText('Locked')).not.toBeInTheDocument()
  })
})
