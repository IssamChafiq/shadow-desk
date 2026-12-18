import type { LucideIcon } from 'lucide-react'
import {
  BookOpen,
  CalendarDays,
  Database,
  FlaskConical,
  GitCompareArrows,
  Grid3x3,
  LayoutDashboard,
  Settings,
  Wallet,
} from 'lucide-react'

export interface NavItem {
  to: string
  label: string
  icon: LucideIcon
}

export interface NavSection {
  title: string
  items: NavItem[]
}

/** Sidebar structure: the daily loop first, then research, then system pages. */
export const NAV_SECTIONS: NavSection[] = [
  {
    title: 'Desk',
    items: [
      { to: '/', label: 'Today', icon: LayoutDashboard },
      { to: '/journal', label: 'Journal', icon: CalendarDays },
      { to: '/paper-accounts', label: 'Paper accounts', icon: Wallet },
    ],
  },
  {
    title: 'Research',
    items: [
      { to: '/lab', label: 'Lab', icon: FlaskConical },
      { to: '/compare', label: 'Compare', icon: GitCompareArrows },
      { to: '/sweeps', label: 'Sweeps & walk-forward', icon: Grid3x3 },
      { to: '/strategies', label: 'Strategies', icon: BookOpen },
    ],
  },
  {
    title: 'System',
    items: [
      { to: '/data', label: 'Data', icon: Database },
      { to: '/settings', label: 'Settings', icon: Settings },
    ],
  },
]
