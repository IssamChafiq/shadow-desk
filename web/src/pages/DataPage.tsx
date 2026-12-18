import { Database } from 'lucide-react'

import { EmptyState } from '@/components/EmptyState'
import { PageHeader } from '@/components/PageHeader'

export function DataPage() {
  return (
    <>
      <PageHeader title="Data" description="Market data coverage, quality checks and universes." />
      <EmptyState icon={Database} title="No market data ingested">
        End-of-day bars from the configured providers, with first and last dates per symbol, data-quality reports and a universe editor. Nothing is ever filled in silently.
      </EmptyState>
    </>
  )
}
