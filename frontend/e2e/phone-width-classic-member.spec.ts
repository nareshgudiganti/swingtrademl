// R05-T01: the classic app screens (App.tsx SCREENS) at phone width (390 px), for members who do not get TradeMind.
// Two kinds of account reach them (App.tsx canSee / canTradeMind):
// - a plan member whose plan has no TradeMind: /home (every plan) and the screens their plan features open;
// - a member while plans are switched off ("sees all") and the brain is off: the full-app screens (Dashboard,
//   Strategies, Capital, Safety). With the brain on, that account would be sent into TradeMind instead.
// Sparse fake data is enough here (full-size data for these screens is out of scope). Fake backend only.
import type { Page, Route } from '@playwright/test'

import { mockApi } from './support/mockApi'
import { expectFits, PHONE_USE } from './support/phoneFit'
import { expect, test } from './support/test'

const json = (route: Route, body: unknown) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })

/** Plan member without TradeMind, holding every other classic feature (shape as in m4-screen-acceptance.spec.ts). */
async function planMember(page: Page) {
  await mockApi(page, { role: 'member' })
  const features = ['picks', 'regime', 'bot_portfolio', 'bot_performance', 'track_record', 'model_lab']
  await page.route(
    (u) => u.pathname === '/api/v1/me/plan',
    (r) => json(r, { plan: 'pro', unrestricted: false, can_manage_plans: false, can_see_real_account: false, plans_enabled: true, brain_enabled: true, previewing: false, features, limits: {} }),
  )
  await page.route(
    (u) => u.pathname === '/api/v1/me/capabilities',
    (r) => json(r, { plan: 'pro', unrestricted: false, previewing: false, capabilities: { 'trademind.view': { allowed: false, reason: 'plan' } } }),
  )
  // Today's picks (/home) reads the plan's picks and the market mood, which the shared fake backend does not serve.
  await page.route((u) => u.pathname === '/api/v1/signals/picks', (r) => json(r, PICKS))
  await page.route(
    (u) => u.pathname === '/api/v1/market-data/regime',
    (r) => json(r, { regime: 'bullish', volatility_level: 'normal', nifty_close: 24512, sma_50: 24100, sma_200: 23300, as_of: '2026-10-16' }),
  )
}

/** Fictional plan picks (the PlanPick shape in src/api/types.ts), one with a long name. */
const PICKS = [
  { symbol: 'FICTOA', name: 'Fictional Alpha Limited', cap_tier: 'large', strategy_name: 'ML swing (large)', price: 1490, confidence: 0.71, stop_loss: 1430, take_profit: 1610, horizon_days: 15, reason: 'Price closed above the high of the last month.', generated_at: '2026-10-16T12:30:00Z' },
  { symbol: 'FICTOLONGNAME001', name: 'Fictional Company With A Very Long Registered Name 1 Limited', cap_tier: 'large', strategy_name: 'ML swing (large)', price: 12345.5, confidence: 0.64, stop_loss: 11851.7, take_profit: 13333.1, horizon_days: 15, reason: 'Strong upward move with rising volume.', generated_at: '2026-10-16T12:30:00Z' },
]

/** A member while plans are off (sees the whole classic app) and the brain is off (so no TradeMind). */
async function seesAllBrainOff(page: Page) {
  await mockApi(page, { role: 'member' })
  await page.route(
    (u) => u.pathname === '/api/v1/me/plan',
    (r) => json(r, { plan: 'free', unrestricted: true, can_manage_plans: false, can_see_real_account: false, plans_enabled: false, brain_enabled: false, previewing: false, features: [], limits: {} }),
  )
  await page.route(
    (u) => u.pathname === '/api/v1/me/capabilities',
    (r) => json(r, { plan: 'free', unrestricted: true, previewing: false, capabilities: { 'trademind.view': { allowed: false, reason: 'brain_off' } } }),
  )
}

const SCREENS: { path: string; account: (page: Page) => Promise<void>; who: string }[] = [
  { path: '/home', account: planMember, who: 'plan member' },
  { path: '/portfolio', account: planMember, who: 'plan member' },
  { path: '/reports', account: planMember, who: 'plan member' },
  { path: '/scans', account: planMember, who: 'plan member' },
  { path: '/model-lab', account: planMember, who: 'plan member' },
  { path: '/dashboard', account: seesAllBrainOff, who: 'plans off, brain off' },
  { path: '/strategies', account: seesAllBrainOff, who: 'plans off, brain off' },
  { path: '/capital', account: seesAllBrainOff, who: 'plans off, brain off' },
  { path: '/safety', account: seesAllBrainOff, who: 'plans off, brain off' },
]

test.describe('phone width, classic screens, member without TradeMind', () => {
  test.use(PHONE_USE)
  for (const { path, account, who } of SCREENS) {
    test(`${path} fits 390 px (member without TradeMind: ${who})`, async ({ page }) => {
      await account(page)
      await page.goto(path)
      await page.waitForLoadState('networkidle')
      await page.waitForTimeout(400)
      await expect(page).toHaveURL(new RegExp(`${path}$`))
      // The classic shell drew this screen: its content area has something in it (not a spinner or a blank page).
      const content = page.locator('main.content')
      await expect(content).toBeVisible()
      await expect(content).not.toHaveText(/^\s*(Loading…)?\s*$/)
      // Measure the finished screen, not its loading state: a refused read (403) is retried a few times before the
      // page shows its error box, so wait until nothing on the screen still says "Loading…".
      await expect(content).not.toContainText('Loading…', { timeout: 20_000 })
      await expectFits(page, `${path} (${who})`)
    })
  }
})
