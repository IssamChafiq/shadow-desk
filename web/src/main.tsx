import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createBrowserRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'

import { AppProviders } from '@/AppProviders'
import { applyTheme, getStoredTheme } from '@/lib/theme'
import { routes } from '@/routes'
import './index.css'

applyTheme(getStoredTheme())

// Data routers are created once, outside the React tree (react-router docs).
const router = createBrowserRouter(routes)

const root = document.getElementById('root')
if (!root) throw new Error('#root element missing from index.html')

createRoot(root).render(
  <StrictMode>
    <AppProviders>
      <RouterProvider router={router} />
    </AppProviders>
  </StrictMode>,
)
