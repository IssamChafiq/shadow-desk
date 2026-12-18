import { LineChart } from 'lucide-react'
import { useParams } from 'react-router'

import { EmptyState } from '@/components/EmptyState'
import { PageHeader } from '@/components/PageHeader'

export function RunDetailPage() {
  const { runId = '' } = useParams()
  return (
    <>
      <PageHeader
        title="Run detail"
        description="Metrics, equity, drawdowns, trades and the exact configuration of one backtest."
      />
      <EmptyState icon={LineChart} title={`Run ${runId} not found`}>
        Backtest runs arrive with the reference engine and the job system. Each result will state
        its engine, price basis, costs, fill timing and trial count.
      </EmptyState>
    </>
  )
}
