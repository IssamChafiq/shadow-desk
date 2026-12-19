import { useCallback, useState } from 'react'
import { Outlet, useNavigate } from 'react-router'

import { ShortcutHelp } from '@/components/layout/ShortcutHelp'
import { Sidebar } from '@/components/layout/Sidebar'
import { TopBar } from '@/components/layout/TopBar'
import { Toaster } from '@/components/ui/sonner'
import { JobNotifier } from '@/features/jobs/JobNotifier'
import { useKeyboardShortcuts } from '@/lib/shortcuts'

export function AppShell() {
  const navigate = useNavigate()
  const [helpOpen, setHelpOpen] = useState(false)
  const openHelp = useCallback(() => setHelpOpen(true), [])
  const goTo = useCallback((path: string) => void navigate(path), [navigate])
  useKeyboardShortcuts({ navigate: goTo, openHelp })

  return (
    <div className="flex h-screen overflow-hidden bg-background text-foreground">
      <Sidebar />
      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar onShowShortcuts={openHelp} />
        <main className="flex-1 overflow-y-auto px-6 py-6">
          <Outlet />
        </main>
      </div>
      <ShortcutHelp open={helpOpen} onOpenChange={setHelpOpen} />
      <JobNotifier />
      <Toaster position="bottom-right" />
    </div>
  )
}
