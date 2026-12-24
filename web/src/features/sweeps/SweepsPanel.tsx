import { Grid3x3 } from 'lucide-react'

import { EmptyState } from '@/components/EmptyState'

export function SweepsPanel() {
  return (
    <EmptyState icon={Grid3x3} title="No sweeps yet">
      Parameter heatmaps that highlight stable plateaus rather than lucky peaks.
    </EmptyState>
  )
}
