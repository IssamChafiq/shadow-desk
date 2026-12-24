import { type Page, expect, test } from '@playwright/test'

// Runs against synthetic FAKE* data served by tests/e2e/serve.py (never real data).
// In the real app: a run on an outside engine ends with the reference
// engine's money, and the strategy page shows the measured parity.

interface StoredRun {
  final_equity: number
  initial_capital: number
  assumptions: { engine: string }
}

/** Run sma_cross on fake_e2e from the Lab on the named engine; returns the run id. */
async function runOn(page: Page, engine: string): Promise<string> {
  await page.goto('/lab')
  await expect(page.getByLabel('Fast')).toBeVisible()
  await page.getByLabel('Universe', { exact: true }).click()
  await page.getByRole('option', { name: /fake_e2e/ }).click()
  await page.getByLabel('Fast').fill('20')
  await page.getByLabel('Slow').fill('120')
  await page.getByLabel('Start').fill('2014-01-02')
  await page.getByLabel('End').fill('2024-03-28')
  await page.getByLabel('Benchmark').fill('FAKEB')
  const radio = page.getByRole('radiogroup', { name: 'Engine' }).getByRole('radio', { name: engine })
  await radio.click()
  await expect(radio).toBeChecked()
  await expect(page.getByText(/This will be trial #\d+/)).toBeVisible()
  await page.getByRole('button', { name: 'Run backtest' }).click()

  const job = page.getByLabel(/Job Backtest sma_cross on fake_e2e/)
  const open = job.getByRole('link', { name: 'Open run' })
  await expect(open).toBeVisible({ timeout: 120_000 })
  const href = await open.getAttribute('href')
  await job.getByRole('button', { name: 'Dismiss job' }).click()
  return href!.split('/').pop()!
}

/** Open Run detail, check its engine label and return the stored run behind it. */
async function inspect(page: Page, runId: string, label: string): Promise<StoredRun> {
  const run = (await (await page.request.get(`/api/v1/runs/${runId}`)).json()) as StoredRun
  await page.goto(`/runs/${runId}`)
  await expect(page.getByLabel('Assumptions').getByText(label, { exact: true })).toBeVisible()
  // The header's "initial capital → final equity" is the stored number.
  const money = run.final_equity.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  await expect(page.getByText(new RegExp(`→ .*${money.replace('.', '\\.')}`))).toBeVisible()
  return run
}

test('a Backtrader run ends like the reference run, and the strategy shows its parity', async ({ page }) => {
  const outsideId = await runOn(page, 'Backtrader')
  const referenceId = await runOn(page, 'Reference')

  const outside = await inspect(page, outsideId, 'Backtrader')
  const reference = await inspect(page, referenceId, 'Reference')
  expect(outside.assumptions.engine).toBe('backtrader')
  expect(reference.assumptions.engine).toBe('reference')
  // The strategy traded, so equal money says something.
  expect(reference.final_equity).not.toBe(reference.initial_capital)
  expect(Math.round(outside.final_equity)).toBe(Math.round(reference.final_equity))

  await page.goto('/strategies/sma_cross')
  const parity = page.getByRole('table', { name: 'Engine parity' })
  for (const engine of ['Reference', 'Backtrader', 'NautilusTrader']) {
    const row = parity.getByRole('row').filter({ has: page.getByRole('cell', { name: engine, exact: true }) })
    await expect(row.getByText('exact', { exact: true })).toBeVisible()
  }
  await expect(parity).toContainText(/Same trades as the reference on 3 datasets \([\d,]+ trades/)
})
