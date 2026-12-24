import { CalendarRange } from 'lucide-react'

import { EmptyState } from '@/components/EmptyState'

export function WalkForwardPanel() {
  return (
    <EmptyState icon={CalendarRange} title="No walk-forward studies yet">
      Walk-forward windows with their chosen parameters, and the in-sample vs out-of-sample degradation ratio.
    </EmptyState>
  )
}
