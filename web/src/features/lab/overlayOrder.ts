import type { OverlayOut } from '@/api/generated/model'
import type { OverlayValues } from '@/features/lab/labForm'

const STAGE_RANK: Record<string, number> = { sleeve: 0, combine: 1, portfolio: 2 }

export const STAGE_LABEL: Record<string, string> = {
  sleeve: 'Each sleeve',
  combine: 'Combine',
  portfolio: 'Portfolio',
}

/** Why the order is invalid (mirrors the API's check), or null. */
export function overlayOrderProblem(chosen: OverlayValues[], catalog: OverlayOut[]): string | null {
  const stages = chosen.map((o) => catalog.find((c) => c.id === o.id)?.stage ?? 'portfolio')
  if (stages.filter((s) => s === 'combine').length > 1) return 'At most one combine overlay (ensemble).'
  const ranks = stages.map((s) => STAGE_RANK[s] ?? 2)
  if (ranks.some((r, i) => i > 0 && r < ranks[i - 1]!)) {
    return 'Overlays run in stage order: each-sleeve overlays first, then the ensemble, then portfolio overlays.'
  }
  return null
}

/** Where a new overlay of ``stage`` goes: after every overlay of the same or an earlier stage. */
export function insertionIndex(chosen: OverlayValues[], catalog: OverlayOut[], stage: string): number {
  const rank = STAGE_RANK[stage] ?? 2
  let at = 0
  chosen.forEach((o, i) => {
    const s = catalog.find((c) => c.id === o.id)?.stage ?? 'portfolio'
    if ((STAGE_RANK[s] ?? 2) <= rank) at = i + 1
  })
  return at
}
