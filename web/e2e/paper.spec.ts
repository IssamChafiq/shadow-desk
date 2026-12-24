import { renameSync, writeFileSync } from 'node:fs'

import { type Page, expect, test } from '@playwright/test'

// Runs against synthetic FAKE* data served by tests/e2e/serve.py (never real data).
// FAKEA and FAKEC are above their slow average at the close of 27 March 2024, and FAKEC
// drops below it at the next close: the first session queues two buys, the second fills
// them and queues the exit of FAKEC.

test.use({ timezoneId: 'UTC' })

/** Move the server's test clock, and the browser's date, to 21:30 UTC on `day`. */
async function moveClock(page: Page, day: string) {
  const path = process.env.SHADOWDESK_E2E_CLOCK_FILE!
  const instant = `${day}T21:30:00+00:00`
  // Replaced in one step: the server processes must never read half a file.
  writeFileSync(`${path}.next`, instant)
  renameSync(`${path}.next`, path)
  await page.clock.setFixedTime(new Date(instant))
}

/** Click Run today and wait for the real worker to finish the job. */
async function runToday(page: Page) {
  await page.getByRole('button', { name: 'Run today' }).click()
  const job = page.getByLabel("Job Run today's paper session")
  await expect(job).toContainText('Done', { timeout: 120_000 })
  await job.getByRole('button', { name: 'Dismiss job' }).click()
}

test('promote a run to paper, run today and read the Today page', async ({ page }) => {
  await moveClock(page, '2024-03-27')

  const runs = await (await page.request.get('/api/v1/runs')).json()
  await page.goto(`/runs/${runs.items[0].run_id}`)
  await page.getByRole('tab', { name: 'Config' }).click()
  await page.getByRole('button', { name: 'Promote to paper' }).click()
  const dialog = page.getByRole('dialog', { name: 'Promote to paper' })
  await expect(dialog.getByLabel('Inception date')).toHaveValue('2024-03-27')
  await expect(dialog).toContainText('Price basis changes')
  await dialog.getByLabel('Name').fill('E2E crossover')
  await dialog.getByRole('button', { name: 'Create account' }).click()
  await expect(page).toHaveURL(/\/paper-accounts$/)

  await page.goto('/')
  const status = page.getByRole('list', { name: 'Session status' })
  await expect(status).toContainText('Not run')
  await runToday(page)

  // First session: nothing can fill yet, the orders wait for the next open.
  await expect(status).toContainText('Done')
  const happened = page.getByRole('region', { name: 'What happened today' })
  const queued = page.getByRole('region', { name: 'Queued for tomorrow' })
  await expect(happened).toContainText('No orders filled')
  await expect(queued.getByRole('listitem')).toHaveCount(2)
  await expect(queued).toContainText('Buy FAKEA')
  await expect(queued).toContainText('Buy FAKEC')

  await moveClock(page, '2024-03-28')
  await page.reload()
  await expect(status).toContainText('Not run')
  await runToday(page)

  await expect(status).toContainText('Done')
  await expect(happened.getByRole('listitem')).toHaveCount(2)
  await expect(happened).toContainText(/Buy [\d,.]+ FAKEA at [\d,.]+ · commission [\d,.]+/)
  await expect(happened).toContainText(/Buy [\d,.]+ FAKEC at [\d,.]+ · commission [\d,.]+/)
  await expect(happened).toContainText(/SMA\(20\) [\d.]+ > SMA\(100\)/)
  await expect(queued).toContainText('Sell FAKEC')
  await expect(queued).toContainText(/SMA\(20\) [\d.]+ <= SMA\(100\) [\d.]+: flat/)

  const leaderboard = page.getByRole('list', { name: 'Leaderboard' })
  const card = leaderboard.getByRole('region', { name: 'E2E crossover' })
  await expect(card).toContainText(/P&L on .*28/)
  await expect(card).toContainText(/[+−-][\d,]+\.\d\d/)
  await expect(card.getByLabel('Assumptions')).toContainText('Raw prices')
  await expect(card.locator('canvas').first()).toBeVisible()

  // Both sessions ran on their own evening, so the journal calls them live.
  await page.goto('/journal?date=2024-03-28')
  await expect(page.getByRole('region', { name: 'Session 2024-03-28' })).toContainText('Revision 1 · live')
})
