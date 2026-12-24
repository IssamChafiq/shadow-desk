import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { describe, expect, it, vi } from 'vitest'

import { SweepsPage } from '@/pages/SweepsPage'

// The page only chooses the panel; each panel has its own tests.
vi.mock('@/features/sweeps/SweepsPanel', () => ({ SweepsPanel: () => <p>sweeps panel</p> }))
vi.mock('@/features/walkforward/WalkForwardPanel', () => ({ WalkForwardPanel: () => <p>walk-forward panel</p> }))

function renderAt(path: string) {
  const router = createMemoryRouter([{ path: '/sweeps', element: <SweepsPage /> }], { initialEntries: [path] })
  render(<RouterProvider router={router} />)
  return router
}

const tab = (name: string) => screen.getByRole('tab', { name })

describe('Sweeps page', () => {
  it.each(['/sweeps', '/sweeps?tab=nonsense'])('opens on the sweeps tab at %s', (path) => {
    renderAt(path)
    expect(tab('Sweeps')).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByText('sweeps panel')).toBeInTheDocument()
    expect(screen.queryByText('walk-forward panel')).not.toBeInTheDocument()
  })

  it('opens the walk-forward tab named in the URL', () => {
    renderAt('/sweeps?tab=walk-forward')
    expect(tab('Walk-forward')).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByText('walk-forward panel')).toBeInTheDocument()
  })

  it('follows the tabs in the URL, keeping the run and dropping the study, without a new history entry', async () => {
    const user = userEvent.setup()
    const router = renderAt('/sweeps?run=r1&study=s1')
    await user.click(tab('Walk-forward'))
    expect(router.state.location.search).toBe('?run=r1&tab=walk-forward')
    expect(router.state.historyAction).toBe('REPLACE')
    expect(screen.getByText('walk-forward panel')).toBeInTheDocument()
    await user.click(tab('Sweeps'))
    expect(router.state.location.search).toBe('?run=r1')
  })
})
