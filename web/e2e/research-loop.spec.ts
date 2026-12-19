import { type Page, expect, test } from '@playwright/test'

// Runs against synthetic FAKE* data served by tests/e2e/serve.py (never real data).

async function runFromLab(page: Page, fast: string): Promise<string> {
  await page.goto('/lab')
  await expect(page.getByLabel('Fast')).toBeVisible()
  // The draft persists in the session: start every run from a known universe and period.
  await page.getByLabel('Universe', { exact: true }).click()
  await page.getByRole('option', { name: /fake_e2e/ }).click()
  await page.getByLabel('Fast').fill(fast)
  await page.getByLabel('Slow').fill('120')
  await page.getByLabel('Start').fill('2014-01-02')
  await page.getByLabel('End').fill('2024-03-28')
  await page.getByLabel('Benchmark').fill('FAKEB')
  await expect(page.getByText(/This will be trial #\d+/)).toBeVisible()
  await page.getByRole('button', { name: 'Run backtest' }).click()

  const job = page.getByLabel(/Job Backtest sma_cross on fake_e2e/)
  await expect(job).toBeVisible()
  const open = job.getByRole('link', { name: 'Open run' })
  await expect(open).toBeVisible({ timeout: 120_000 })
  const href = await open.getAttribute('href')
  expect(href).toMatch(/^\/runs\/r-\d{8}-\d{6}-[0-9a-f]{6}$/)
  // Dismiss the finished job so the next run's card is the only one.
  await job.getByRole('button', { name: 'Dismiss job' }).click()
  return href!.split('/').pop()!
}

test('build a backtest in the Lab, run it and inspect it', async ({ page }) => {
  const runId = await runFromLab(page, '20')
  await page.goto(`/runs/${runId}`)

  await expect(page.getByRole('heading', { name: 'sma_cross on fake_e2e v1' })).toBeVisible()
  const assumptions = page.getByLabel('Assumptions')
  await expect(assumptions).toContainText('reference')
  await expect(assumptions).toContainText('Adjusted prices')
  await expect(assumptions).toContainText('next open')
  await expect(assumptions).toContainText(/#\d+ in sma_cross:fake_e2e/)
  const metrics = page.getByLabel('Metrics')
  await expect(metrics).toContainText('CAGR')
  await expect(metrics).toContainText(/trial #\d+ in family/)

  // Charts render on a canvas.
  await expect(page.getByRole('img', { name: 'Equity curve against the benchmark' }).locator('canvas').first()).toBeVisible()
  await expect(page.getByRole('img', { name: 'Monthly returns heatmap' }).locator('canvas').first()).toBeVisible()

  await page.getByRole('tab', { name: 'Trades', exact: true }).click()
  const trades = page.getByRole('table', { name: 'Trades', exact: true })
  await expect(trades.getByRole('row').nth(1)).toContainText(/SMA\(20\)/)

  await page.getByRole('tab', { name: 'Price & trades' }).click()
  await expect(page.getByRole('img', { name: /FAKEA price chart with trades/ }).locator('canvas').first()).toBeVisible()
  await expect(page.getByText(/indicators: sma_fast, sma_slow/)).toBeVisible()
})

test('compare two runs side by side', async ({ page }) => {
  const first = await runFromLab(page, '10')
  const second = await runFromLab(page, '40')
  await page.goto(`/compare?runs=${first},${second}`)

  const table = page.getByRole('table', { name: 'Metrics comparison' })
  await expect(table).toBeVisible()
  await expect(table.locator('[data-best="true"]').first()).toBeVisible()
  await expect(page.getByRole('img', { name: 'Rebased equity curves' }).locator('canvas').first()).toBeVisible()
  await expect(page.getByRole('img', { name: 'Correlation matrix' }).locator('canvas').first()).toBeVisible()
})
