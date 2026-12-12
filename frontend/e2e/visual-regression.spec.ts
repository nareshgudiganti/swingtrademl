// #953 / #296: visual regression of the 5 key screens (Today, Discover, Groww Tracker, Portfolio, Admin), each at
// desktop (1280 px) and phone (390 px) width, on the fake backend's fictional data only. Nothing real is shown.
//
// How it stays steady: the clock is frozen, animations and the caret are switched off, the new look is forced, and
// any element marked data-visual-mask is masked (none needed today: all data is fixed). A small threshold (100 pixels per screen) absorbs
// anti-aliasing noise but not a real layout or colour change.
//
// HOW TO UPDATE THE BASELINES (only when a screen change is intended)
//   Baselines are Linux images (e2e/visual-regression.spec.ts-snapshots/*-chromium-linux.png). Fonts and text
//   rendering differ between machines (even the official Playwright Docker image does not match the GitHub runner
//   exactly), so the images must be made by CI. Never commit Windows or Mac images: on those systems this file is
//   skipped. Steps:
//     1. Push your branch. In GitHub: Actions > "Visual baselines" > Run workflow (choose your branch).
//     2. Download the "visual-baselines" artifact (fictional screens only) and copy the PNGs into
//        frontend/e2e/visual-regression.spec.ts-snapshots/ (the command  gh run download <run-id> -n visual-baselines
//        -D frontend/e2e/visual-regression.spec.ts-snapshots  does it; delete the old PNGs first).
//     3. Open the changed PNGs, commit them with the change, and say in the PR why they moved.
//   A failing check writes its own diff to frontend/test-results/ (nothing is uploaded by the e2e job).
import type { Page } from '@playwright/test'

import { mockApi } from './support/mockApi'
import { expect, test } from './support/test'

const FROZEN = new Date('2026-10-16T10:30:00+05:30')
const SIZES = {
  desktop: { width: 1280, height: 800 },
  phone: { width: 390, height: 844 },
} as const

// Screenshots differ by operating system and fonts; only the Linux (CI) images are committed.
test.skip(process.platform !== 'linux' && !process.env.CI, 'Baselines are Linux images; run in CI (see the header). CI never skips.')

/** One invented Groww Tracker row; every number is made up. */
function trackerRow(symbol: string, over: Record<string, unknown> = {}) {
  return {
    symbol, name: `${symbol} Ltd`, added_at: '2026-10-05T05:00:00Z', note: null, buy_price: 300, bought_on: '2026-10-05',
    quantity: 7, invested: 2100, profit_amount: 120, entry_price: 300, entry_source: 'your_price', last_price: 317,
    return_pct: 5.6, today_pct: 0.4, days_done: 6, day_number: 7, score_today: 78, score_prev: 77, score_delta: 1, score_first: 72,
    scores: [72, 75, 77, 78].map((score, i) => ({ date: `2026-10-${12 + i}`, score })),
    closes: [300, 305, 311, 317].map((close, i) => ({ date: `2026-10-${12 + i}`, close })),
    state: 'ok', source: 'manual', held_state: 'unknown', groww_synced_at: null, pending_sale_qty: null, ...over,
  }
}

// Layered after mockApi (a later page.route wins) so the Groww Tracker has fixed fictional rows to draw.
async function growwRows(page: Page) {
  await page.route(
    (u) => u.pathname === '/api/v1/me/watchlist/tracker',
    (r) => r.fulfill({ json: { as_of: '2026-10-16', horizon_days: 15, items: [trackerRow('ALPHA'), trackerRow('DELTA', { return_pct: -2.1, last_price: 68.5, buy_price: 70, entry_price: 70, quantity: 2, invested: 140, profit_amount: -3 }), trackerRow('ECHO', { return_pct: 8.4, last_price: 400, buy_price: 369, entry_price: 369 })] } }),
  )
}


const SCREENS: { name: string; path: string; before?: (p: Page) => Promise<void> }[] = [
  { name: 'today', path: '/trademind' },
  { name: 'discover', path: '/trademind/opportunities' },
  { name: 'groww-tracker', path: '/trademind/groww-tracker', before: growwRows },
  { name: 'portfolio', path: '/trademind/portfolio' },
  { name: 'admin', path: '/trademind/admin' },
]

for (const [size, viewport] of Object.entries(SIZES)) {
  test.describe(`visual: ${size}`, () => {
    test.use({ viewport, isMobile: size === 'phone', hasTouch: size === 'phone', deviceScaleFactor: 1 })
    for (const s of SCREENS) {
      test(`${s.name} (${size})`, async ({ page }) => {
        // No network for fonts: Inter loads live from Google Fonts, so block it and use the fixed fallback font.
        await page.route(/^https:\/\/fonts\.(googleapis|gstatic)\.com\//, (r) => r.abort())
        await page.clock.install({ time: FROZEN })
        await mockApi(page, { role: 'owner' })
        await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
        await s.before?.(page)
        await page.goto(s.path)
        await page.waitForLoadState('networkidle')
        await page.evaluate(() => document.fonts.ready)
        await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
        await page.clock.runFor(1000)
        await expect(page).toHaveScreenshot(`${s.name}-${size}.png`, {
          fullPage: true,
          animations: 'disabled',
          caret: 'hide',
          maxDiffPixels: 100,
          mask: [page.locator('[data-visual-mask]')],
        })
      })
    }
  })
}
