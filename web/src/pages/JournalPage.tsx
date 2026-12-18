import { CalendarDays } from 'lucide-react'

import { EmptyState } from '@/components/EmptyState'
import { PageHeader } from '@/components/PageHeader'

export function JournalPage() {
  return (
    <>
      <PageHeader title="Journal" description="The immutable record of every session, day by day." />
      <EmptyState icon={CalendarDays} title="No recorded sessions">
        A calendar heatmap of daily P&amp;L per account. Click a day to open its fills, orders, positions, ledger entries and the bar values used.
      </EmptyState>
    </>
  )
}
