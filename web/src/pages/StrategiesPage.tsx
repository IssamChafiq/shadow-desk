import { BookOpen } from 'lucide-react'

import { EmptyState } from '@/components/EmptyState'
import { PageHeader } from '@/components/PageHeader'

export function StrategiesPage() {
  return (
    <>
      <PageHeader title="Strategies" description="The strategy library: economic rationale, rules, parameters and references." />
      <EmptyState icon={BookOpen} title="The strategy library is empty">
        Each strategy will have a page explaining why it might work, its rules in plain language, its known failure modes, academic references and its parity status per engine.
      </EmptyState>
    </>
  )
}
