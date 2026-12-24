import { Keyboard, Moon, Sun } from 'lucide-react'

import { HealthIndicator } from '@/components/layout/HealthIndicator'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { JobsDrawer } from '@/features/jobs/JobsDrawer'
import { NotificationsDrawer } from '@/features/notifications/NotificationsDrawer'
import { useTheme } from '@/lib/theme'

interface TopBarProps {
  onShowShortcuts: () => void
}

export function TopBar({ onShowShortcuts }: TopBarProps) {
  const { theme, toggleTheme } = useTheme()
  const nextTheme = theme === 'dark' ? 'light' : 'dark'

  return (
    <div className="flex h-12 shrink-0 items-center justify-between border-b px-4">
      <Badge variant="outline" title="No broker connection, no real orders, ever.">
        Paper only
      </Badge>
      <div className="flex items-center gap-1">
        <JobsDrawer />
        <NotificationsDrawer />
        <HealthIndicator />
        <Button variant="ghost" size="icon" aria-label="Keyboard shortcuts" onClick={onShowShortcuts}>
          <Keyboard />
        </Button>
        <Button variant="ghost" size="icon" aria-label={`Switch to ${nextTheme} theme`} onClick={toggleTheme}>
          {theme === 'dark' ? <Sun /> : <Moon />}
        </Button>
      </div>
    </div>
  )
}
