import { LayoutDashboard } from 'lucide-react'

import { EmptyState } from '@/components/EmptyState'
import { PageHeader } from '@/components/PageHeader'

export function TodayPage() {
  return (
    <>
      <PageHeader title="Today" description="What every paper account did in the latest session." />
      <EmptyState icon={LayoutDashboard} title="No paper accounts yet">
        Fills at today's open, mark-to-market P&amp;L against the benchmark, orders queued for tomorrow with their reasons, and the leaderboard will appear here once paper accounts exist.
      </EmptyState>
    </>
  )
}
