import { Grid3x3 } from 'lucide-react'

import { EmptyState } from '@/components/EmptyState'
import { PageHeader } from '@/components/PageHeader'

export function SweepsPage() {
  return (
    <>
      <PageHeader title="Sweeps &amp; walk-forward" description="Test how robust a strategy is to its parameters and to time." />
      <EmptyState icon={Grid3x3} title="No sweeps yet">
        Parameter heatmaps that highlight stable plateaus rather than lucky peaks, walk-forward windows with their chosen parameters, and the in-sample vs out-of-sample degradation ratio.
      </EmptyState>
    </>
  )
}
