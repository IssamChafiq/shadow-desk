import { type Locator, type Page, expect, test } from '@playwright/test'

// Runs against synthetic FAKE* data served by tests/e2e/serve.py (never real data).
// In the real app: every Sharpe has its trial count, the walk-forward
// report renders, and the vault refuses a run until an unlock is logged.
//
// This file must stay the last one (Playwright runs files alphabetically, one worker):
// it leaves the vault unlocked, which tags every later run.

const FAMILY = 'sma_cross:fake_e2e'
/** The server starts with 1990 as its vault (tests/_support/api.py); the new period keeps all of it. */
const VAULT_START = '1990-01-01'
const VAULT_END = '2023-12-31'
const REASON = 'End-to-end check of the final hold-out test'

test.describe.configure({ mode: 'serial' })

let runId: string

interface Trials {
  trial_count: number
  dsr: number | null
}

async function api<T>(page: Page, path: string): Promise<T> {
  const response = await page.request.get(`/api/v1${path}`)
  expect(response.ok(), `GET ${path}`).toBe(true)
  return (await response.json()) as T
}

const familyCount = async (page: Page) => (await api<Trials>(page, `/trials/${FAMILY}`)).trial_count
const storedRuns = async (page: Page) => (await api<{ total: number }>(page, '/runs?limit=1')).total

/**
 * The TrialNote in ``scope`` that says this many trials ("12 trials · DSR 41 %"). Matched as its
 * own element: in the text of a whole block the count runs into the Sharpe before it.
 */
const trialNote = (scope: Locator, count: number) => scope.getByText(new RegExp(`^${count} trials? · DSR `))
const twoDecimals = (value: number) => value.toFixed(2)

/** Fill the Lab with the sma_cross run this file makes twice over the same period. */
async function fillLab(page: Page, fast: string) {
  await page.goto('/lab')
  await expect(page.getByLabel('Fast')).toBeVisible()
  await page.getByLabel('Universe', { exact: true }).click()
  await page.getByRole('option', { name: /fake_e2e/ }).click()
  await page.getByLabel('Fast').fill(fast)
  await page.getByLabel('Slow').fill('120')
  await page.getByLabel('Start').fill('2014-01-02')
  await page.getByLabel('End').fill('2024-03-28')
  await page.getByLabel('Benchmark').fill('FAKEB')
  await expect(page.getByText(/This will be trial #\d+/)).toBeVisible()
}

/** Submit the filled Lab and wait for the run; returns its id. */
async function runBacktest(page: Page): Promise<string> {
  await page.getByRole('button', { name: 'Run backtest' }).click()
  const job = page.getByLabel(/Job Backtest sma_cross on fake_e2e/)
  const open = job.getByRole('link', { name: 'Open run' })
  await expect(open).toBeVisible({ timeout: 120_000 })
  const href = await open.getAttribute('href')
  await job.getByRole('button', { name: 'Dismiss job' }).click()
  return href!.split('/').pop()!
}

/** Choose the parameter and values of one axis of a sweep or walk-forward. */
async function fillAxis(page: Page, number: number, parameter: string, values: string) {
  await page.getByLabel(`Parameter ${number}`, { exact: true }).click()
  await page.getByRole('option', { name: parameter, exact: true }).click()
  await page.getByLabel(`Values of axis ${number}, comma-separated`).fill(values)
}

async function expectCanvas(scope: Locator) {
  await expect(scope.locator('canvas').first()).toBeVisible()
}

test('a Lab run is one trial of its family', async ({ page }) => {
  await fillLab(page, '15')
  runId = await runBacktest(page)

  const count = await familyCount(page)
  await page.goto(`/runs/${runId}`)
  await expect(trialNote(page.getByLabel('Metrics'), count)).toBeVisible()
})

test('a 2 x 2 sweep of that run shows four points and adds four trials', async ({ page }) => {
  const before = await familyCount(page)
  await page.goto(`/runs/${runId}`)
  await page.getByRole('link', { name: 'Sweep this run' }).click()
  await expect(page).toHaveURL(new RegExp(`/sweeps\\?run=${runId}`))

  await fillAxis(page, 1, 'Fast', '10, 30')
  await page.getByRole('button', { name: 'Add a parameter' }).click()
  await fillAxis(page, 2, 'Slow', '100, 150')
  await expect(page.getByText(`Adds 4 trials to this family (now ${before}).`)).toBeVisible()
  await page.getByRole('button', { name: 'Run sweep' }).click()

  const table = page.getByRole('table', { name: 'Sweep points' })
  await expect(table).toBeVisible({ timeout: 120_000 })
  // The header and the four points.
  await expect(table.getByRole('row')).toHaveCount(5)
  await expect(page.getByRole('region', { name: 'Refused points' })).toHaveCount(0)

  const after = await familyCount(page)
  expect(after - before).toBe(4)

  const studyId = new URL(page.url()).searchParams.get('study')!
  const sweep = await api<{ result: { points: { sharpe: number | null }[] }; trials: Trials }>(page, `/sweeps/${studyId}`)
  expect(sweep.trials.trial_count).toBe(after)
  const best = Math.max(...sweep.result.points.flatMap((p) => (p.sharpe === null ? [] : [p.sharpe])))
  const headline = page.getByRole('paragraph').filter({ hasText: 'Best Sharpe' })
  await expect(headline).toContainText(`Best Sharpe ${twoDecimals(best)}`)
  await expect(trialNote(headline, after)).toBeVisible()
})

test('a walk-forward from that run renders its report', async ({ page }) => {
  const before = await familyCount(page)
  await page.goto(`/sweeps?tab=walk-forward&run=${runId}`)
  await fillAxis(page, 1, 'Fast', '10, 30')
  await page.getByRole('button', { name: 'Run walk-forward' }).click()

  const windows = page.getByRole('table', { name: 'Walk-forward windows' })
  await expect(windows).toBeVisible({ timeout: 150_000 })
  for (const name of ['Out-of-sample result', 'Out-of-sample equity', 'Windows', 'Assumptions and limits']) {
    await expect(page.getByRole('region', { name, exact: true })).toBeVisible()
  }
  await expectCanvas(page.getByRole('region', { name: 'Out-of-sample equity' }))

  const studyId = new URL(page.url()).searchParams.get('study')!
  const study = await api<{ result: { metrics: { sharpe: number }; windows: unknown[] }; trials: Trials }>(page, `/walkforward/${studyId}`)
  expect(study.result.windows.length).toBeGreaterThan(0)
  await expect(windows.getByRole('row')).toHaveCount(study.result.windows.length + 1)

  // One trial per parameter set, not one per window.
  const after = await familyCount(page)
  expect(after - before).toBe(2)
  expect(study.trials.trial_count).toBe(after)
  const headline = page.getByRole('region', { name: 'Out-of-sample result' }).getByRole('paragraph').first()
  await expect(headline).toContainText(`Out-of-sample Sharpe ${twoDecimals(study.result.metrics.sharpe)}`)
  await expect(trialNote(headline, after)).toBeVisible()
})

test('the Robustness tab computes and renders, without adding trials', async ({ page }) => {
  const before = await familyCount(page)
  await page.goto(`/runs/${runId}`)
  await page.getByRole('tab', { name: 'Robustness' }).click()
  await page.getByRole('button', { name: 'Compute robustness' }).click()

  const bootstrap = page.getByRole('region', { name: 'Bootstrap', exact: true })
  await expect(bootstrap).toBeVisible({ timeout: 150_000 })
  const costs = page.getByRole('region', { name: 'Cost sensitivity', exact: true })
  const starts = page.getByRole('region', { name: 'Start-date sensitivity', exact: true })

  const [listed] = await api<{ study_id: string }[]>(page, `/validation/studies?kind=robustness&run_id=${runId}`)
  const study = await api<{ result: { bootstrap: { sharpe: { estimate: number; low: number; high: number } } } }>(
    page,
    `/validation/${listed!.study_id}`,
  )
  const { estimate, low, high } = study.result.bootstrap.sharpe
  const table = bootstrap.getByRole('table', { name: 'Bootstrap intervals' })
  await expect(table.getByRole('row')).toHaveCount(4)
  const sharpe = table.getByRole('row').filter({ hasText: 'Sharpe' })
  await expect(sharpe).toContainText(twoDecimals(estimate))
  await expect(sharpe).toContainText(`${twoDecimals(low)} to ${twoDecimals(high)}`)

  const after = await familyCount(page)
  expect(after).toBe(before)
  await expect(trialNote(sharpe, after)).toBeVisible()

  await expect(costs.getByRole('table', { name: 'Cost sensitivity' })).toBeVisible()
  await expectCanvas(costs)
  await expect(trialNote(starts, after)).toBeVisible()
  await expectCanvas(starts)
  await starts.getByText('All start dates').click()
  await expect(starts.getByRole('table', { name: 'Start-date sensitivity' })).toBeVisible()
})

test('the vault refuses a run until an unlock is logged, then tags it post-vault', async ({ page }) => {
  await page.goto('/settings')
  const vault = page.getByRole('region', { name: 'Vault' })
  await expect(vault.getByText('Locked', { exact: true })).toBeVisible()
  await vault.getByLabel('Vault start').fill(VAULT_START)
  await vault.getByLabel('Vault end').fill(VAULT_END)
  await vault.getByRole('button', { name: 'Save vault' }).click()
  await expect(vault).toContainText(`${VAULT_START} to ${VAULT_END}`)
  await expect(vault.getByText('Locked', { exact: true })).toBeVisible()

  // Locked: the server refuses the run, and nothing is stored or counted.
  const runs = await storedRuns(page)
  const trials = await familyCount(page)
  await fillLab(page, '25')
  await expect(page.getByText(`Vault locked: ${VAULT_START} to ${VAULT_END}.`)).toBeVisible()
  const answered = page.waitForResponse((r) => r.request().method() === 'POST' && new URL(r.url()).pathname === '/api/v1/runs')
  await page.getByRole('button', { name: 'Run backtest' }).click()
  const refusal = await answered
  expect(refusal.status()).toBe(422)
  const problem = (await refusal.json()) as { errors: { msg: string }[] }
  const reason = problem.errors[0]!.msg
  expect(reason).toContain(`${VAULT_START} to ${VAULT_END} is the vault`)
  // Shown only once the server has answered; the hint at End was there before.
  await expect(page.getByText('Some fields need attention.')).toBeVisible()
  await expect(page.locator('#end-problem')).toContainText(reason)
  expect(await storedRuns(page)).toBe(runs)
  expect(await familyCount(page)).toBe(trials)

  // Unlock, with a reason and the typed word.
  await page.goto('/settings')
  await vault.getByRole('button', { name: 'Unlock the vault…' }).click()
  const dialog = page.getByRole('dialog', { name: 'Unlock the vault?' })
  const confirm = dialog.getByRole('button', { name: 'Unlock the vault' })
  await expect(confirm).toBeDisabled()
  await dialog.getByLabel('Reason').fill(REASON)
  await expect(confirm).toBeDisabled()
  await dialog.getByLabel('Type "unlock" to confirm').fill('unlock')
  await confirm.click()
  await expect(dialog).toBeHidden()
  await expect(vault.getByText('Unlocked', { exact: true })).toBeVisible()
  await expect(vault.getByRole('list', { name: 'Unlock log' }).getByRole('listitem')).toContainText(REASON)

  // The same run is now allowed, and says what it is.
  await fillLab(page, '25')
  await expect(page.getByText(`Vault unlocked (${VAULT_START} to ${VAULT_END})`)).toBeVisible()
  const tagged = await runBacktest(page)
  expect(await storedRuns(page)).toBe(runs + 1)
  await page.goto(`/runs/${tagged}`)
  await expect(page.getByLabel('Metrics').getByText('post-vault', { exact: true })).toBeVisible()

  // The run made before the unlock is not tagged.
  await page.goto(`/runs/${runId}`)
  await expect(trialNote(page.getByLabel('Metrics'), await familyCount(page))).toBeVisible()
  await expect(page.getByText('post-vault', { exact: true })).toHaveCount(0)
})
