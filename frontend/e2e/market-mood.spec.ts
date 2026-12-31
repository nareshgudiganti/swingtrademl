// V3-D-03: Today, Market, Portfolio and Reports (on the test trades page) say the market mood is the last nightly Brain decision, with its time,
// and keep a newer, stricter daytime check visible, in both looks. Fictional data.
import { expect, test } from '@playwright/test'

import latestRun from './fixtures/brain-latest-run.json' with { type: 'json' }
import { mockApi } from './support/mockApi'

const WHEN = 'the last nightly Brain decision (16 Oct 2026, 6:00 pm IST)'
const CHECK = { run_id: 'day', run_at: '2026-10-17T11:15+05:30', mode: 'NO_NEW_TRADES', reason: 'The market fell sharply today.' }
const WARNING = 'A newer Brain check (17 Oct 2026, 11:15 am IST) was stricter: new buys are paused. The Brain said then: “The market fell sharply today.”'

for (const look of ['new', 'classic']) {
  for (const path of ['/trademind', '/trademind/market', '/trademind/overview', '/trademind/testing']) {
    if (look === 'classic' && path === '/trademind/overview') continue // the classic page shows no market mood
    for (const width of [1280, 375]) {
      test(`${look} look, ${path}, ${width} px: the mood has its time, and the newer warning shows once`, async ({ page }) => {
        await page.setViewportSize({ width, height: 900 })
        await page.addInitScript((l) => localStorage.setItem('tm-look', l), look)
        await mockApi(page)
        await page.route((u) => u.pathname === '/api/v1/brain/runs/latest', (r) => r.fulfill({ json: { ...latestRun, stricter_daytime_check: CHECK } }))
        // The fake server has no idea report; a failed read keeps the Reports card (a 404 would hide it).
        await page.route((u) => u.pathname.endsWith('/idea-report'), (r) => r.fulfill({ status: 500, json: { detail: 'x' } }))
        await page.goto(path)
        await expect(page.getByText(WHEN).first()).toBeVisible()
        await expect(page.getByText('This is not the live market.').first()).toBeVisible()
        await expect(page.getByText(WARNING)).toHaveCount(1)
        await expect(page.getByText(WARNING)).toBeVisible()
        await expect(page.getByText(/market today|today['’]s market|situation today|no new buys today|this risky/i)).toHaveCount(0)
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
        if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/${look}-${path.split('/').pop()}-${width}.png` })
      })
    }
  }
}
