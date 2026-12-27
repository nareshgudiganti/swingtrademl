// V2-M06-T04 (TM-074): the screens show the server's figures; they do not work out their own.
//
// How it tells the difference: the fake server sends figures that deliberately do NOT add up (a total that is not the
// sum of its rows, a percent that does not follow from the prices). A screen that shows the server's figure passes; a
// screen that does its own sum shows a different number and fails.
//
// "Known mismatch" tests pin what the screen shows TODAY next to what the server sent, for the findings of
// docs/ai/v2-tracker/audits/V2-M06-T04.md. When one is fixed its test fails: turn it into a normal test of the server's
// figure. Do not add one for a new mismatch: fix the screen.
import type { Locator, Page } from '@playwright/test'

import brief from './fixtures/beginner-stock-infy.json' with { type: 'json' }
import latestRun from './fixtures/brain-latest-run.json' with { type: 'json' }
import positions from './fixtures/positions.json' with { type: 'json' }
import summary from './fixtures/portfolio-summary.json' with { type: 'json' }
import { mockApi, type Role } from './support/mockApi'
import { expect, openPage, test } from './support/test'

const json = (body: unknown) => ({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })

// Rows sum to +1,554 open profit; the server says −4,321. 777 on 11,400 is 6.8%; the server says 12.3%.
const ROWS = positions.map((p) => ({ ...p, has_price: true, price_status: 'ok', unrealized_pnl: 777, unrealized_pnl_pct: 0.1234, day_pnl: 55 }))
const SUMMARY = {
  ...summary, total_value: 812_345, cash: 600_000, holdings_value: 112_344, realized_pnl: 100, unrealized_pnl: 200,
  total_pnl: -4_321, total_return_pct: -0.0777, day_pnl: -909,
}
// Total value never moves, so a screen that worked out the fall itself would say 0%. The server says 9.9%.
const CURVE = ['2026-10-14', '2026-10-15', '2026-10-16'].map((date) => ({
  date, total_value: 812_345, cash: 700_001, holdings_value: 112_344, day_pnl: 0, drawdown_pct: 0.099, open_positions: 2,
}))
const REAL = { cash_available: 25_000, invested: 1_000, current_value: 2_000, total_pnl: -333, total_pnl_pct: -0.0456, day_pnl: 44, account_value: 9_999, stocks: 3 }

async function setup(page: Page, look: 'new' | 'classic' = 'new', role: Role = 'owner') {
  await mockApi(page, { role })
  await page.addInitScript((l) => localStorage.setItem('tm-look', l), look)
}

/** The paper books answered with `rows` and `sum`. */
async function book(page: Page, rows: unknown = ROWS, sum: unknown = SUMMARY) {
  await page.route((u) => u.pathname === '/api/v1/portfolio/positions/detailed', (r) => r.fulfill(json(rows)))
  await page.route((u) => u.pathname === '/api/v1/portfolio/summary', (r) => r.fulfill(json(sum)))
  await page.route((u) => u.pathname === '/api/v1/portfolio/equity-curve', (r) => r.fulfill(json(CURVE)))
}

/** Everything on the page. */
const main = (page: Page): Locator => page.locator('body')
/** One figure box, found by its exact label. */
const box = (page: Page, label: string): Locator => page.getByText(label, { exact: true }).locator('xpath=..')

test.describe('the server’s figure is shown as sent', () => {
  test('Portfolio, classic look: value, profit and return', async ({ page }) => {
    await setup(page, 'classic')
    await book(page)
    await openPage(page, '/trademind/portfolio')
    await expect(main(page)).toContainText('8,12,345')
    await expect(main(page)).toContainText('−₹4,321')
    await expect(main(page)).toContainText('7.8%')
  })

  test('Portfolio, new look: total value and each stock’s own gain', async ({ page }) => {
    await setup(page)
    await book(page)
    await openPage(page, '/trademind/overview')
    await expect(main(page)).toContainText('8,12,345')
    const held = page.getByTestId('held-table')
    await expect(held).toContainText('+12.3%')
    await expect(held).toContainText('+₹777')
  })

  test('Today and Portfolio say the same total', async ({ page }) => {
    await setup(page)
    await book(page)
    await openPage(page, '/trademind')
    await expect(main(page)).toContainText('8,12,345')
  })

  test('Risk: how far below the peak comes from the server, not from the values on the chart', async ({ page }) => {
    await setup(page)
    await book(page)
    await openPage(page, '/trademind/risk')
    // The ring and its label, not the chart below it, which draws the same served figure.
    await expect(page.getByText(/^Drawdown \(halt at/).locator('xpath=../..')).toContainText('9.9%')
  })

  test('the owner’s real account: every total as sent', async ({ page }) => {
    await setup(page)
    await page.route((u) => u.pathname === '/api/v1/portfolio/real/account', (r) => r.fulfill(json(REAL)))
    await openPage(page, '/trademind/holdings')
    await expect(main(page)).toContainText('333')
    await expect(main(page)).toContainText('4.6%') // 2,000 on 1,000 would be 100%
  })

  test('the stock page: money at stake is the server’s, after charges', async ({ page }) => {
    await setup(page, 'classic')
    await openPage(page, '/trademind/stock/INFY')
    await expect(main(page)).toContainText('402')
    await expect(main(page)).toContainText('680')
  })
})

test.describe('fixed findings (F1, F3, F4)', () => {
  const trace = (page: Page) =>
    page.route((u) => /^\/api\/v1\/brain\/runs\/[^/]+\/trace$/.test(u.pathname), (r) => r.fulfill(json({ trace: [] })))
  const openRisk = async (page: Page) => {
    await openPage(page, '/trademind/ai/INFY')
    await page.getByText('Risk Analysis', { exact: true }).click()
  }

  test('F1: AI Decision shows the server’s money at stake, the same as the stock page', async ({ page }) => {
    await setup(page)
    await trace(page)
    await openRisk(page)
    await expect(main(page)).toContainText('If the plan stop is reached you lose about ₹402.10')
    await expect(main(page)).toContainText('you would gain about ₹680.40')
    await expect(main(page)).not.toContainText('₹300') // the page's old sum: (1,480 − 1,430) × 6, no charges
  })

  test('F1: figures that belong to another answer are not shown', async ({ page }) => {
    await setup(page)
    await trace(page)
    const other = { ...brief, q2_brain: { ...brief.q2_brain, decision: { ...brief.q2_brain.decision, id: 999 } } }
    await page.route((u) => u.pathname === '/api/v1/beginner/stock/INFY', (r) => r.fulfill(json(other)))
    await openRisk(page)
    await expect(main(page)).toContainText('₹ at stake')
    await expect(main(page)).toContainText('Not available')
    await expect(main(page)).not.toContainText('402.10')
  })

  test('F1: a member gets no rupee figures and the page does not ask for them', async ({ page }) => {
    await setup(page, 'new', 'member')
    const asked: string[] = []
    page.on('request', (r) => void (r.url().includes('/beginner/stock/') && asked.push(r.url())))
    // As the real server answers a member: no size.
    const run = { ...latestRun, decisions: latestRun.decisions.map((d) => ({ ...d, qty: 0 })) }
    await page.route((u) => u.pathname === '/api/v1/brain/runs/latest', (r) => r.fulfill(json(run)))
    await openPage(page, '/trademind/ai/INFY')
    await expect(page.getByText('Risk Analysis', { exact: true })).toBeVisible()
    asked.length = 0
    await page.getByText('Risk Analysis', { exact: true }).click()
    await expect(main(page)).toContainText('risk check')
    await expect(main(page)).not.toContainText('₹ at stake')
    expect(asked).toEqual([])
  })

  test('F3: Paper testing: "Invested" is the money put in, with today’s value beside it', async ({ page }) => {
    await setup(page)
    await book(page)
    await openPage(page, '/trademind/testing')
    await expect(box(page, 'Invested').first()).toContainText('₹21,130')
    await expect(box(page, 'Invested').first()).toContainText('worth ₹21,340 now')
  })

  test('F3: with nothing held, Paper testing says only that', async ({ page }) => {
    await setup(page)
    await openPage(page, '/trademind/testing')
    await expect(box(page, 'Invested').first()).toHaveText('Invested₹00 open positions')
  })

  test('F4: Paper testing: a move nobody knows is "Not available", never ₹0', async ({ page }) => {
    await setup(page)
    await book(page, ROWS.map((p) => ({ ...p, day_pnl: null })))
    await openPage(page, '/trademind/testing')
    await expect(box(page, "Today's profit / loss")).toContainText('Not available')
    await expect(box(page, "Today's profit / loss")).not.toContainText('₹0')
    await expect(page.getByText('Best today', { exact: true })).toHaveCount(0)
  })

  test('F4: one known move of two: only that one counts, and the box says so', async ({ page }) => {
    await setup(page)
    await book(page, ROWS.map((p, i) => ({ ...p, day_pnl: i === 0 ? 55 : null })))
    await openPage(page, '/trademind/testing')
    const today = box(page, "Today's profit / loss")
    await expect(today).toContainText('₹55 (+0.5%)') // 55 on 11,681: the unknown stock is not in the percent
    await expect(today).toContainText('1 of 2 stocks')
  })
})

test.describe('known mismatch: what the screen shows today, next to what the server sent', () => {
  test('F2: Paper testing adds up its own total: +1,654, where the server says −4,321', async ({ page }) => {
    await setup(page)
    await book(page)
    await openPage(page, '/trademind/testing')
    await expect(box(page, 'Total profit / loss')).toContainText('1,654') // 777 + 777 from the rows + 100 banked
    await expect(main(page)).not.toContainText('4,321')
  })
})

// The server refusing these routes to everyone but the owner is proved by the backend's access snapshot
// (tests/test_capability_access_snapshot_335.py). Here: the app does not even ask.
const OWNER_PAGES = [
  '/trademind/observatory', '/trademind/paper-observatory', '/trademind/evidence-index', '/trademind/evidence-index/runs',
  '/trademind/research-journal', '/trademind/explainer', '/trademind/risk', '/trademind/testing', '/trademind/holdings',
]
const OWNER_DATA = /^\/api\/v1\/(brain\/observatory|paper\/observatory|assistant|real-report|portfolio\/real)(\/|$)/

test.describe('owner-only evidence stays with the owner', () => {
  for (const role of ['member', 'tester'] as const) {
    test(`${role}: every owner-only page sends them away and asks for no owner-only data`, async ({ page }) => {
      const asked: string[] = []
      page.on('request', (r) => {
        const { pathname, searchParams } = new URL(r.url())
        if (OWNER_DATA.test(pathname) || searchParams.get('book') === 'real') asked.push(pathname)
      })
      await setup(page, 'new', role)
      for (const path of OWNER_PAGES) {
        await openPage(page, path)
        await expect(page, path).not.toHaveURL(new RegExp(`${path}$`))
        await expect(page.getByTestId('nav-today')).toBeVisible()
      }
      expect(asked).toEqual([])
    })
  }
})
