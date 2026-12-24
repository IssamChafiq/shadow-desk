import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { TrialContext } from '@/api/generated/model'
import { TrialNote } from '@/features/validation/TrialNote'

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

const trials = (extra: Partial<TrialContext> = {}): TrialContext => ({ family: 'sma_cross:fake_universe', trial_count: 12, dsr: 0.41, expected_max_sharpe: 0.85, post_vault: false, ...extra })

// Rendered without any provider, as later screens' tests do.
const show = (extra?: Partial<TrialContext>) => render(<TrialNote trials={trials(extra)} />)

describe('TrialNote', () => {
  it('shows the trial count and the DSR', () => {
    show()
    expect(screen.getByText('12 trials · DSR 41 %')).toBeInTheDocument()
    expect(screen.queryByText('post-vault')).not.toBeInTheDocument()
  })

  it('says one trial in the singular and n/a without a DSR', () => {
    show({ trial_count: 1, dsr: null, expected_max_sharpe: null })
    const text = screen.getByText('1 trial · DSR n/a')
    expect(text.parentElement).toHaveAccessibleDescription(/cannot be computed \(yet\) for this result/)
    expect(text.parentElement).not.toHaveAccessibleDescription(/luck benchmark/)
  })

  it.each([
    [0.9999, '>99 %'],
    [0.995, '>99 %'],
    [0.994, '99 %'],
    [0.0001, '<1 %'],
    [0.006, '1 %'],
    [1, '100 %'],
    [0, '0 %'],
  ])('never rounds %s to a certainty: %s', (dsr, text) => {
    show({ dsr })
    expect(screen.getByText(`12 trials · DSR ${text}`)).toBeInTheDocument()
  })

  it('marks a post-vault result in words and explains it', () => {
    show({ post_vault: true })
    expect(screen.getByText('post-vault').parentElement).toHaveAccessibleDescription(/no longer an untouched test/)
  })

  it('mentions the original trial number only when given', () => {
    const { unmount } = render(<TrialNote trials={trials()} trialNumber={3} />)
    expect(screen.getByText('12 trials · DSR 41 %').parentElement).toHaveAccessibleDescription(/trial #3 of its family/)
    unmount()
    show()
    expect(screen.getByText('12 trials · DSR 41 %').parentElement).not.toHaveAccessibleDescription(/trial #/)
  })

  it('explains both numbers in a tooltip on keyboard focus', async () => {
    const user = userEvent.setup()
    show()
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument()
    await user.tab()
    const tooltip = await screen.findByRole('tooltip')
    expect(tooltip).toHaveTextContent('how many configurations were tried in this research family, up to now')
    expect(tooltip).toHaveTextContent('probability that the true Sharpe is above the best Sharpe luck alone would give')
    expect(tooltip).toHaveTextContent('annualised Sharpe of 0.85')
    expect(tooltip).not.toHaveTextContent('Post-vault')
  })

  it('lets a click reach a clickable row', async () => {
    const user = userEvent.setup()
    const onClick = vi.fn<() => void>()
    render(
      <div onClick={onClick}>
        <TrialNote trials={trials()} />
      </div>,
    )
    await user.click(screen.getByText('12 trials · DSR 41 %'))
    expect(onClick).toHaveBeenCalledOnce()
  })
})
