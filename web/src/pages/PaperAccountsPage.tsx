import { Wallet } from 'lucide-react'

import { EmptyState } from '@/components/EmptyState'
import { PageHeader } from '@/components/PageHeader'

export function PaperAccountsPage() {
  return (
    <>
      <PageHeader title="Paper accounts" description="Forward simulations advanced one trading session per day." />
      <EmptyState icon={Wallet} title="No paper accounts">
        Promote a validated Lab configuration to create a paper account, then follow its equity since inception, with backfilled and live segments shown apart.
      </EmptyState>
    </>
  )
}
