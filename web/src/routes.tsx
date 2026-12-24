import type { RouteObject } from 'react-router'

import { AppShell } from '@/components/layout/AppShell'
import { DataPage } from '@/pages/DataPage'
import { NotFoundPage } from '@/pages/NotFoundPage'
import { RouteErrorPage } from '@/pages/RouteErrorPage'
import { SettingsPage } from '@/pages/SettingsPage'
import { SweepsPage } from '@/pages/SweepsPage'
import { TodayPage } from '@/pages/TodayPage'

export const routes: RouteObject[] = [
  {
    path: '/',
    Component: AppShell,
    ErrorBoundary: RouteErrorPage,
    children: [
      { index: true, Component: TodayPage },
      // Heavy pages load their own chunks (forms, echarts, lightweight-charts) on first visit.
      { path: 'paper-accounts', lazy: async () => ({ Component: (await import('@/pages/PaperAccountsPage')).PaperAccountsPage }) },
      { path: 'journal', lazy: async () => ({ Component: (await import('@/pages/JournalPage')).JournalPage }) },
      { path: 'lab', lazy: async () => ({ Component: (await import('@/pages/LabPage')).LabPage }) },
      { path: 'runs/:runId', lazy: async () => ({ Component: (await import('@/pages/RunDetailPage')).RunDetailPage }) },
      { path: 'compare', lazy: async () => ({ Component: (await import('@/pages/ComparePage')).ComparePage }) },
      { path: 'sweeps', Component: SweepsPage },
      { path: 'strategies', lazy: async () => ({ Component: (await import('@/pages/StrategiesPage')).StrategiesPage }) },
      { path: 'strategies/:strategyId', lazy: async () => ({ Component: (await import('@/pages/StrategyDetailPage')).StrategyDetailPage }) },
      { path: 'data', Component: DataPage },
      { path: 'settings', Component: SettingsPage },
      { path: '*', Component: NotFoundPage },
    ],
  },
]
