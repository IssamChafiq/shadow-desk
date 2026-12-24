import { tmpdir } from 'node:os'
import { join } from 'node:path'

import { defineConfig, devices } from '@playwright/test'

// Smoke tests: Lab -> run -> Run detail -> Compare, and promote -> Run today -> Today.
// `just e2e` builds the UI first; tests/e2e/serve.py seeds synthetic FAKE* data into a
// throwaway directory and runs the real API and worker on it.
const PORT = 8765

// The server's test clock (tests/e2e/serve.py). Set here so the server and the specs share the path.
process.env.SHADOWDESK_E2E_CLOCK_FILE ??= join(tmpdir(), 'shadowdesk-e2e-clock')

export default defineConfig({
  testDir: './e2e',
  timeout: 180_000,
  expect: { timeout: 60_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list'], ['html', { open: 'never' }]],
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 1000 } } }],
  webServer: {
    command: 'uv run --no-sync python tests/e2e/serve.py',
    cwd: '..',
    url: `http://127.0.0.1:${PORT}/api/v1/health`,
    timeout: 180_000,
    reuseExistingServer: false,
    stdout: 'pipe',
  },
})
