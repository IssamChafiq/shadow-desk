import { describe, expect, it } from 'vitest'

import type { JournalEntryView } from '@/api/generated/model'
import { diffRevisions } from '@/features/journal/revisionDiff'

// Synthetic FAKE revisions.
const position = (symbol: string, quantity: number) => ({ symbol, quantity, price: 100, value: 100 * quantity, weight: 0.1 })
const entry: JournalEntryView = {
  revision: 1,
  kind: 'live',
  backfilled: false,
  created_at: '2024-03-27T22:00:00Z',
  fills: [],
  orders: [],
  positions: [position('FAKE.PA', 10)],
  equity: { session: '2024-03-27', equity: 100_000, cash: 99_000, gross_exposure: 0.01, net_exposure: 0.01 },
  metrics: { equity_change: 0, daily_return: 0, warnings: [] },
  bars: { 'FAKE.PA': { close: 100 } },
  code_version: 'fake-1',
  data_revision_note: null,
  content_hash: 'a',
  snapshot_hash: 'a',
}

describe('diffRevisions', () => {
  it('is empty when only bookkeeping and bars differ', () => {
    const next = { ...entry, revision: 2, kind: 'recompute' as const, content_hash: 'b', snapshot_hash: 'b', bars: {} }
    expect(diffRevisions(entry, next)).toEqual([])
  })

  it('matches rows by symbol and reports added and changed fields', () => {
    const next: JournalEntryView = {
      ...entry,
      positions: [position('FAKEA', 1), position('FAKE.PA', 12)],
      metrics: { ...entry.metrics, warnings: ['fake warning'] },
      code_version: 'fake-2',
    }
    const changes = diffRevisions(entry, next)
    expect(changes).toContainEqual({ field: 'positions · FAKE.PA · quantity', before: 10, after: 12 })
    expect(changes).toContainEqual({ field: 'positions · FAKE.PA · value', before: 1000, after: 1200 })
    expect(changes).toContainEqual({ field: 'positions · FAKEA · quantity', before: null, after: 1 })
    expect(changes).toContainEqual({ field: 'metrics · warnings · 1', before: null, after: 'fake warning' })
    expect(changes).toContainEqual({ field: 'code_version', before: 'fake-1', after: 'fake-2' })
    expect(changes.map((c) => c.field)).not.toContain('positions · FAKE.PA · price')
  })

  it('tells two fills of one symbol and side apart', () => {
    const fill = (quantity: number) => ({ symbol: 'FAKEA', side: 'buy' as const, quantity }) as JournalEntryView['fills'][number]
    const changes = diffRevisions({ ...entry, fills: [fill(1), fill(2)] }, { ...entry, fills: [fill(1), fill(3)] })
    expect(changes).toEqual([{ field: 'fills · FAKEA buy #2 · quantity', before: 2, after: 3 }])
  })
})
