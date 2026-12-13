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
  // Model Lab's calibration tables and Reports' trade tables need rows to lay out; the shared fake backend has none.
  await page.route((u) => u.pathname === '/api/v1/ml/calibration', (r) => json(r, CALIBRATION))
  await page.route((u) => u.pathname === '/api/v1/portfolio/trades', (r) => json(r, TRADES))
}

/** Fictional calibration report (the CalibrationReport shape in src/api/types.ts). */
const CALIBRATION = {
  source: 'signals',
  mode: 'paper',
  strategy_id: null,
  since: null,
  model_id: 12,
  label_kind: 'triple barrier, +8% / -4% in 15 days',
  total_scored: 1234,
  excluded_below_min: 56,
  brier_score: 0.231,
  buckets: [0.5, 0.6, 0.7, 0.8, 0.9].map((lower, i) => ({
    lower,
    upper: lower + 0.1,
    n: [412, 365, 260, 140, 57][i]!,
    wins: [190, 180, 140, 80, 20][i]!,
    observed_rate: [0.46, 0.49, 0.54, 0.57, 0.35][i]!,
    mean_confidence: lower + 0.05,
    calibration_gap: [0.09, 0.16, 0.21, 0.28, 0.6][i]!,
    mean_outcome_pct: [0.4, 0.9, 1.6, 2.1, -0.8][i]!,
    worst_outcome_pct: -4,
    meaningful: i < 4,
  })),
}

/** Six fictional finished paper trades (the Trade shape in src/api/types.ts). */
const TRADES = Array.from({ length: 6 }, (_, i) => ({
  id: 8000 + i,
  symbol: `FICTO${String.fromCharCode(65 + i)}`,
  mode: 'paper',
  quantity: 40,
  entry_price: 1480,
  exit_price: i % 2 ? 1598.4 : 1420.8,
  entry_at: `2026-09-${String(10 + i).padStart(2, '0')}T04:00:00Z`,
  exit_at: `2026-09-${String(20 + i).padStart(2, '0')}T09:45:00Z`,
  holding_days: 10,
  gross_pnl: i % 2 ? 4736 : -2368,
  charges: 120,
  net_pnl: i % 2 ? 4616 : -2488,
  return_pct: i % 2 ? 0.08 : -0.04,
  exit_reason: i % 2 ? 'target' : 'stop_loss',
  exit_reason_label: i % 2 ? 'Reached the +8% target' : 'Stopped out at the 4% stop-loss',
  sell_label: 'PAPER SELL executed',
  book_label: 'Bot (Paper)',
  is_win: i % 2 === 1,
  stop_loss: 1420.8,
  take_profit: 1598.4,
  entry_confidence: 0.68,
  last_confidence: 0.61,
  strategy_name: 'ML swing (large)',
  cap_tier: 'large',
  price_5d_after_exit: null,
  return_5d_after_exit: null,
  price_15d_after_exit: null,
  return_15d_after_exit: null,
}))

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

// marker: text only that screen draws once its data is in. error: the screen's real final state for this account is
// an error card (Safety reads owner-only data), so that card is the marker and the no-error check is skipped.
const SCREENS: { path: string; account: (page: Page) => Promise<void>; who: string; marker: RegExp; error?: boolean }[] = [
  { path: '/home', account: planMember, who: 'plan member', marker: /market mood/i },
  { path: '/portfolio', account: planMember, who: 'plan member', marker: /practice money/i },
  { path: '/reports', account: planMember, who: 'plan member', marker: /every trade/i },
  { path: '/scans', account: planMember, who: 'plan member', marker: /scan results/i },
  { path: '/model-lab', account: planMember, who: 'plan member', marker: /calls scored/i },
  { path: '/dashboard', account: seesAllBrainOff, who: 'plans off, brain off', marker: /needs attention/i },
  { path: '/strategies', account: seesAllBrainOff, who: 'plans off, brain off', marker: /new strategy/i },
  { path: '/capital', account: seesAllBrainOff, who: 'plans off, brain off', marker: /where your money is/i },
  { path: '/safety', account: seesAllBrainOff, who: 'plans off, brain off', marker: /could not load: owner only/i, error: true },
]

test.describe('phone width, classic screens, member without TradeMind', () => {
  test.use(PHONE_USE)
  for (const { path, account, who, marker, error } of SCREENS) {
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
      // The real screen, not the app's "Not in your plan" card or a failed read.
      await expect(content.getByText(marker).first()).toBeVisible()
      await expect(content).not.toContainText(/not in your plan/i)
      if (!error) await expect(content).not.toContainText(/could not load/i)
      await expectFits(page, `${path} (${who})`)
    })
  }
})
