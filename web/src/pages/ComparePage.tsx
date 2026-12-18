import { GitCompareArrows } from 'lucide-react'

import { EmptyState } from '@/components/EmptyState'
import { PageHeader } from '@/components/PageHeader'

export function ComparePage() {
  return (
    <>
      <PageHeader title="Compare" description="Put two to six runs side by side." />
      <EmptyState icon={GitCompareArrows} title="Nothing to compare yet">
        Overlaid equity curves, an aligned metrics table, the correlation of daily returns and a drawdown overlay.
      </EmptyState>
    </>
  )
}
