import type { RouteObject } from 'react-router'

import { AppShell } from '@/components/layout/AppShell'
import { ComparePage } from '@/pages/ComparePage'
import { DataPage } from '@/pages/DataPage'
import { JournalPage } from '@/pages/JournalPage'
import { LabPage } from '@/pages/LabPage'
import { NotFoundPage } from '@/pages/NotFoundPage'
import { PaperAccountsPage } from '@/pages/PaperAccountsPage'
import { RouteErrorPage } from '@/pages/RouteErrorPage'
import { RunDetailPage } from '@/pages/RunDetailPage'
import { SettingsPage } from '@/pages/SettingsPage'
import { StrategiesPage } from '@/pages/StrategiesPage'
import { SweepsPage } from '@/pages/SweepsPage'
import { TodayPage } from '@/pages/TodayPage'

export const routes: RouteObject[] = [
  {
    path: '/',
    Component: AppShell,
    ErrorBoundary: RouteErrorPage,
    children: [
      { index: true, Component: TodayPage },
      { path: 'journal', Component: JournalPage },
      { path: 'paper-accounts', Component: PaperAccountsPage },
      { path: 'lab', Component: LabPage },
      { path: 'runs/:runId', Component: RunDetailPage },
      { path: 'compare', Component: ComparePage },
      { path: 'sweeps', Component: SweepsPage },
      { path: 'strategies', Component: StrategiesPage },
      { path: 'data', Component: DataPage },
      { path: 'settings', Component: SettingsPage },
      { path: '*', Component: NotFoundPage },
    ],
  },
]
