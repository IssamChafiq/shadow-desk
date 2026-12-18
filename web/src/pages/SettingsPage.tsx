import { Settings as SettingsIcon } from 'lucide-react'

import { EmptyState } from '@/components/EmptyState'
import { PageHeader } from '@/components/PageHeader'

export function SettingsPage() {
  return (
    <>
      <PageHeader title="Settings" description="Cost defaults, schedule, vault, theme and feature flags." />
      <EmptyState icon={SettingsIcon} title="Settings are read-only for now">
        Defaults currently live in config/settings.yaml. Editing them from the UI arrives with the settings API.
      </EmptyState>
    </>
  )
}
