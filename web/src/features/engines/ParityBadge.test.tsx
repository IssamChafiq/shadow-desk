import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { EngineParity, EngineParityStatus } from '@/api/generated/model'
import { TooltipProvider } from '@/components/ui/tooltip'
import { ParityBadge } from '@/features/engines/ParityBadge'

// jsdom has no ResizeObserver, which the open tooltip needs to size its arrow.
beforeEach(() => {
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  )
})

afterEach(() => {
  vi.unstubAllGlobals()
})

const parity = (status: EngineParityStatus): EngineParity => ({ engine: 'backtrader', status, note: `Note on ${status}.`, trades: 0, datasets: 0 })

const show = (status: EngineParityStatus) =>
  render(
    <TooltipProvider>
      <ParityBadge parity={parity(status)} />
    </TooltipProvider>,
  )

describe('ParityBadge', () => {
  it.each([
    ['exact', 'exact', 'secondary'],
    ['approximate', 'approximate', 'outline'],
    ['failing', 'failing', 'destructive'],
    ['pending', 'not tested', 'ghost'],
  ] as const)('says %s in words, with its own variant and the note as description', (status, text, variant) => {
    show(status)
    const badge = screen.getByText(text)
    expect(badge).toHaveAttribute('data-variant', variant)
    expect(badge).toHaveAccessibleDescription(`Note on ${status}.`)
  })

  it('shows the note as a tooltip on keyboard focus', async () => {
    const user = userEvent.setup()
    show('exact')
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument()
    await user.tab()
    expect(await screen.findByRole('tooltip')).toHaveTextContent('Note on exact.')
  })
})
