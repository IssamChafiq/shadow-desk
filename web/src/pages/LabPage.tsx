import { FlaskConical } from 'lucide-react'

import { EmptyState } from '@/components/EmptyState'
import { PageHeader } from '@/components/PageHeader'

export function LabPage() {
  return (
    <>
      <PageHeader title="Lab" description="Configure a backtest: strategy, parameters, overlays, universe, period, costs and engine." />
      <EmptyState icon={FlaskConical} title="The backtest builder is not wired yet">
        Parameter forms will be generated from each strategy's schema, with a visible vault boundary on the date range and a live count of trials in the strategy family.
      </EmptyState>
    </>
  )
}
