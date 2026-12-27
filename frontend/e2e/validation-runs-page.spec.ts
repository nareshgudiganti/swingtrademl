// Past test runs (/trademind/evidence-index/runs, owner only, V2-M05-T05), in a real browser: reached from the Evidence
// index, answer first, a run's record on request saying so where it found nothing, members and testers
// sent away, no sideways scroll on a phone. Fake backend, fictional runs.
//
// That the server itself refuses everyone but the owner is covered by
// backend/tests/test_brain_observatory_validation_runs.py::test_no_one_but_the_owner_may_open_it.
import type { Page } from '@playwright/test'

import type { ValidationRuns } from '../src/trademind/validationRuns'
import { mockApi, type Role } from './support/mockApi'
import { expect, openPage, test } from './support/test'

const json = (body: unknown, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) })
const LONG = `docs/brain/evidence/${'very_long_demo_name_'.repeat(5)}.json`

const RUNS: ValidationRuns = {
  runs: [
    {
      id: 'demo', title: 'Demo run', report: LONG, state: 'ok', note: '', period_from: '2024-01-01', period_to: '2024-06-30', period_label: 'Days tested', checks: [],
      reviewed_verdict: false,
      lineage: [
        { id: 'model', label: 'Model', value: 'demo_model', source: `${LONG} (field model)`, problem: false },
        { id: 'commit', label: 'Code version (commit)', value: null, source: null, problem: false },
      ],
      missing: [],
      errors: [{ text: 'Demo: one day failed.', source: `${LONG} (field window.failed_days)`, problem: false }],
      limitations: [{ text: 'Demo limit of this run.', source: 'docs/brain/evidence/demo.md (its limits section)', problem: false }],
    },
  ],
  counts: { runs: 1, unreadable: 0, withheld: 0, commit_not_found: 1, limits_not_found: 0, quote_problems: 0 },
  limits: ['Demo: this does not judge a run.'],
}

async function setup(page: Page, role: Role = 'owner', status = 200, body: unknown = RUNS) {
  await mockApi(page, { role })
  const reads: string[] = []
  const writes: string[] = []
  page.on('request', (r) => {
    if (r.url().includes('/api/v1/') && r.method() !== 'GET') writes.push(`${r.method()} ${new URL(r.url()).pathname}`)
  })
  await page.route(
    (u) => u.pathname === '/api/v1/brain/observatory/validation-runs',
    (r) => {
      reads.push(r.request().method())
      return r.fulfill(json(body, status))
    },
  )
  await page.route(
    (u) => u.pathname === '/api/v1/brain/observatory/evidence-index',
    (r) => r.fulfill(json({ sections: [], limits: [] })),
  )
  await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
  return { reads, writes }
}

const screen = (page: Page) => page.getByTestId('validation-runs')

test.describe('Past test runs', () => {
  test('owner: from the Evidence index, the answer first, the record on request, nothing sent', async ({ page }) => {
    const { reads, writes } = await setup(page)
    await openPage(page, '/trademind/evidence-index')
    await page.getByTestId('evidence-runs-link').click()
    await expect(page).toHaveURL(/\/trademind\/evidence-index\/runs$/)
    await expect(page.getByTestId('runs-answer')).toHaveText('1 past test run is on record.')
    await expect(page.getByTestId('subnav').getByRole('link', { name: 'Past test runs' })).toHaveAttribute('aria-current', 'page')
    await expect(page.getByTestId('subnav').locator('[aria-current]')).toHaveCount(1)
    const run = page.getByTestId('run-demo')
    await expect(run.getByText('Demo limit of this run.')).toBeHidden()
    await run.locator('summary').click()
    await expect(run.getByText('Demo limit of this run.')).toBeVisible()
    await expect(run.getByTestId('fact-commit')).toContainText('Not found by this screen. See the report.')
    await expect(run.getByTestId('run-missing')).toContainText('Nothing found by this screen. See the report.')
    await expect(run.getByTestId('run-errors')).toContainText('Demo: one day failed.')
    expect(reads).toEqual(['GET'])
    expect(writes).toEqual([])
  })

  test('owner: a server problem says so and offers another try', async ({ page }) => {
    await setup(page, 'owner', 500, { detail: 'boom' })
    await openPage(page, '/trademind/evidence-index/runs')
    await expect(screen(page).getByRole('button', { name: 'Try again' })).toBeVisible()
    await expect(page.getByTestId('runs-answer')).toHaveCount(0)
  })

  test('at 375 px the page does not scroll sideways, even with a run open', async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 800 })
    await setup(page)
    await openPage(page, '/trademind/evidence-index/runs')
    await page.getByTestId('run-demo').locator('summary').click()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  })

  for (const role of ['member', 'tester'] as const) {
    test(`${role}: the address goes to Today and nothing is asked for`, async ({ page }) => {
      const { reads } = await setup(page, role)
      await openPage(page, '/trademind/evidence-index/runs')
      await expect(page).toHaveURL(/\/trademind$/)
      await expect(screen(page)).toHaveCount(0)
      expect(reads).toEqual([])
    })
  }
})
