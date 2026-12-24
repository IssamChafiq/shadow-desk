import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { VaultOut } from '@/api/generated/model'
import { UnlockDialog } from '@/features/vault/UnlockDialog'

const VAULT: VaultOut = { start: '2025-12-17', end: '2026-12-16', locked: true, source: 'today', unlocks: [] }

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
type FetchFn = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>
let fetchMock: ReturnType<typeof vi.fn<FetchFn>>
const onClose = vi.fn<() => void>()

beforeEach(() => {
  onClose.mockReset()
  fetchMock = vi.fn<FetchFn>(async () => json({ ...VAULT, locked: false }))
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

function renderDialog() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <UnlockDialog vault={VAULT} onClose={onClose} />
    </QueryClientProvider>,
  )
}

const button = () => screen.getByRole('button', { name: 'Unlock the vault' })
const reason = () => screen.getByLabelText('Reason')
const word = () => screen.getByLabelText('Type "unlock" to confirm')

describe('Unlock dialog', () => {
  it('says that it is permanent and what it costs', () => {
    renderDialog()
    expect(screen.getByRole('dialog')).toHaveTextContent(/2025-12-17 to 2026-12-16.*permanent/)
    expect(screen.getByRole('dialog')).toHaveTextContent(/tagged post-vault.*only honest final test/)
  })

  it('stays disabled until there is both a reason and the typed word', async () => {
    const user = userEvent.setup()
    renderDialog()
    expect(button()).toBeDisabled()
    await user.type(word(), 'unlock')
    expect(button()).toBeDisabled()
    // Nine characters, padded with spaces the API would strip.
    await user.type(reason(), '   123456789   ')
    expect(button()).toBeDisabled()
    await user.clear(reason())
    await user.type(reason(), '1234567890')
    expect(button()).toBeEnabled()
    await user.clear(word())
    await user.type(word(), 'unloc')
    expect(button()).toBeDisabled()
    expect(reason()).toHaveAttribute('maxlength', '500')
  })

  it('sends the trimmed reason and closes', async () => {
    const user = userEvent.setup()
    renderDialog()
    await user.type(reason(), '  Final test of the stack  ')
    await user.type(word(), 'unlock')
    await user.click(button())
    await vi.waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(JSON.parse(String(fetchMock.mock.calls[0]![1]!.body))).toEqual({ reason: 'Final test of the stack' })
  })

  it('shows a refusal of the reason and stays open', async () => {
    const message = 'The vault 2025-12-17 to 2026-12-16 is already unlocked.'
    fetchMock.mockImplementation(async () => json({ title: 'Validation failed', status: 422, errors: [{ loc: ['body', 'reason'], msg: message, type: 'value_error' }] }, 422))
    const user = userEvent.setup()
    renderDialog()
    await user.type(reason(), 'Final test of the stack')
    await user.type(word(), 'unlock')
    await user.click(button())
    expect(await screen.findByText(message)).toBeInTheDocument()
    expect(reason()).toHaveAttribute('aria-invalid', 'true')
    expect(onClose).not.toHaveBeenCalled()
  })
})
