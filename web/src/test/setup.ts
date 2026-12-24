import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach, beforeAll } from 'vitest'

// Vitest globals are off, so Testing Library cannot register its auto-cleanup.
afterEach(cleanup)

// jsdom lacks these DOM APIs that Radix Select uses; no-op stubs are enough in tests.
Element.prototype.scrollIntoView ??= () => {}
Element.prototype.hasPointerCapture ??= () => false
Element.prototype.releasePointerCapture ??= () => {}

// Lazy routes load their chunk on first visit. Under a parallel run that cold import can
// outlast a findBy* timeout, so every test file loads them once before its first test.
beforeAll(async () => {
  await Promise.all([
    import('@/pages/JournalPage'),
    import('@/pages/LabPage'),
    import('@/pages/RunDetailPage'),
    import('@/pages/ComparePage'),
    import('@/pages/PaperAccountsPage'),
    import('@/pages/StrategiesPage'),
    import('@/pages/StrategyDetailPage'),
  ])
}, 30_000)
