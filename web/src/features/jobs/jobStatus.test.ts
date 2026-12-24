import { QueryClient } from '@tanstack/react-query'
import { describe, expect, it } from 'vitest'

import { invalidateAfterJob } from '@/features/jobs/jobStatus'

const KEYS = {
  runs: ['/api/v1/runs', { limit: 10 }],
  run: ['/api/v1/runs/r1'],
  compare: ['/api/v1/runs/compare', ['r1', 'r2']],
  defaults: ['/api/v1/runs/defaults'],
  equity: ['/api/v1/runs/r1/equity'],
  trades: ['/api/v1/runs/r1/trades'],
  trials: ['/api/v1/trials/sma_cross:fake_universe'],
  studies: ['/api/v1/validation/studies', { kind: 'sweep' }],
  sweep: ['/api/v1/sweeps/s1'],
  walkForward: ['/api/v1/walkforward/w1'],
  robustness: ['/api/v1/validation/v1'],
  health: ['/api/v1/health'],
}

/** The names of the queries a finished job of this kind marks stale. */
function invalidated(kind: string): string[] {
  const client = new QueryClient()
  for (const key of Object.values(KEYS)) client.setQueryData(key, {})
  invalidateAfterJob(client, { kind })
  return Object.entries(KEYS)
    .filter(([, key]) => client.getQueryState(key)?.isInvalidated)
    .map(([name]) => name)
    .sort()
}

const sorted = (...names: (keyof typeof KEYS)[]) => names.sort()

describe('invalidateAfterJob', () => {
  it('refreshes a sweep, the studies, the trials and every DSR after a sweep', () => {
    expect(invalidated('sweep')).toEqual(sorted('health', 'sweep', 'studies', 'trials', 'runs', 'run', 'compare'))
  })

  it('does the same for a walk-forward, on its own endpoints', () => {
    expect(invalidated('walk_forward')).toEqual(sorted('health', 'walkForward', 'studies', 'trials', 'runs', 'run', 'compare'))
  })

  it('leaves the runs alone after a robustness study, which records no trial', () => {
    expect(invalidated('robustness')).toEqual(sorted('health', 'robustness', 'studies', 'trials'))
  })

  it('refreshes the trials and every DSR after a backtest, not the run series', () => {
    expect(invalidated('backtest')).toEqual(sorted('health', 'trials', 'runs', 'run', 'compare'))
  })
})
