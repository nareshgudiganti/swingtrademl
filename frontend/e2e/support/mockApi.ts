// A fake backend for the browser tests. Every request the app makes to /api/v1/... is answered here from the
// JSON files in ../fixtures (paper mode, made-up plain values), so the tests never need a server, a database or
// a Kite login, and can never reach production.
//
// Anything not listed answers 404 {"detail": "..."}, the same way the real API says "nothing here"; screens
// already show their own empty / error state for that. Writes (POST/PUT/PATCH/DELETE) are refused with 403,
// except signing in, so a test can never "place" anything even by accident.

import type { Page, Route } from '@playwright/test'

import adminPlans from '../fixtures/admin-plans.json' with { type: 'json' }
import alertSettings from '../fixtures/alert-settings.json' with { type: 'json' }
import authOptions from '../fixtures/auth-options.json' with { type: 'json' }
import brainAlerts from '../fixtures/brain-alerts.json' with { type: 'json' }
import brainChanges from '../fixtures/brain-changes.json' with { type: 'json' }
import brainHealth from '../fixtures/brain-health.json' with { type: 'json' }
import brainLatestRun from '../fixtures/brain-latest-run.json' with { type: 'json' }
import brainLearning from '../fixtures/brain-learning.json' with { type: 'json' }
import beginnerStockInfy from '../fixtures/beginner-stock-infy.json' with { type: 'json' }
import brainStage from '../fixtures/brain-stage.json' with { type: 'json' }
import horizonReport from '../fixtures/horizon-report.json' with { type: 'json' }
import marketSession from '../fixtures/market-session.json' with { type: 'json' }
import tradingRules from '../fixtures/trading-rules.json' with { type: 'json' }
import meMember from '../fixtures/me-member.json' with { type: 'json' }
import meOwner from '../fixtures/me-owner.json' with { type: 'json' }
import meTester from '../fixtures/me-tester.json' with { type: 'json' }
import planMember from '../fixtures/plan-member.json' with { type: 'json' }
import planOwner from '../fixtures/plan-owner.json' with { type: 'json' }
import planTester from '../fixtures/plan-tester.json' with { type: 'json' }
import portfolioSummary from '../fixtures/portfolio-summary.json' with { type: 'json' }
import positions from '../fixtures/positions.json' with { type: 'json' }
import realAccount from '../fixtures/real-account.json' with { type: 'json' }
import realTax from '../fixtures/real-tax.json' with { type: 'json' }
import riskEvents from '../fixtures/risk-events.json' with { type: 'json' }
import riskLimits from '../fixtures/risk-limits.json' with { type: 'json' }
import scoreBands from '../fixtures/score-bands.json' with { type: 'json' }
import safetyState from '../fixtures/safety-state.json' with { type: 'json' }
import status from '../fixtures/status.json' with { type: 'json' }
import strategies from '../fixtures/strategies.json' with { type: 'json' }
import v1Picks from '../fixtures/v1-picks.json' with { type: 'json' }
import strategySignals from '../fixtures/strategy-signals.json' with { type: 'json' }

// tester: sees the whole app while plans are off, but never the owner's private areas (like the real server).
export type Role = 'owner' | 'member' | 'tester'

export const FAKE_TOKEN = 'e2e-fake-token-not-a-real-jwt'
const TOKEN_STORAGE = 'stml.token' // same key as src/api/client.ts
const TOUR_KEY_PREFIX = 'tm.tour.seen.v1:' // same key as tourKey() in src/trademind/tourRules.ts

/** Trading days before 2026-10-16 (weekends skipped), oldest first, stamped IST midnight like real candles. */
function tradingDays(n: number): Date[] {
  const days: Date[] = []
  const d = new Date(Date.UTC(2026, 9, 16))
  while (days.length < n) {
    const wd = d.getUTCDay()
    if (wd !== 0 && wd !== 6) days.unshift(new Date(d.getTime() - 5.5 * 3600_000))
    d.setUTCDate(d.getUTCDate() - 1)
  }
  return days
}

/** Where each made-up price walk ends, close to the levels in the fixtures. */
const LAST_PRICE: Record<string, number> = { INFY: 1490, TCS: 3912, RELIANCE: 1372, HDFCBANK: 1650, ITC: 420 }

/** A gentle made-up price walk ending at LAST_PRICE, the same every run so counts never wobble. */
function candles(symbol: string, n: number) {
  const days = tradingDays(Math.min(Math.max(n, 1), 260))
  const closes: number[] = []
  let price = 1
  for (let i = 0; i < days.length; i++) {
    price *= 1 + Math.sin(i / 3) * 0.008 + 0.001
    closes.push(price)
  }
  const scale = (LAST_PRICE[symbol] ?? 1000) / closes[closes.length - 1]!
  const round = (x: number) => Math.round(x * 100) / 100
  return days.map((day, i) => {
    const close = round(closes[i]! * scale)
    const open = round((closes[i - 1] ?? closes[i]!) * scale)
    return {
      ts: day.toISOString(),
      open,
      high: round(Math.max(open, close) * 1.006),
      low: round(Math.min(open, close) * 0.994),
      close,
      volume: 100_000 + i * 1_000,
    }
  })
}

function equityCurve(n: number) {
  return tradingDays(Math.min(n, 15)).map((day, i) => ({
    date: new Date(day.getTime() + 5.5 * 3600_000).toISOString().slice(0, 10),
    total_value: 979_792 + i * 15,
    cash: 979_792 - (i > 8 ? 21_130 : 0),
    holdings_value: i > 8 ? 21_130 + i * 15 : 0,
    day_pnl: 15,
    drawdown_pct: 0,
    open_positions: i > 8 ? 2 : 0,
  }))
}

function scoreTrail(symbol: string) {
  return {
    symbol,
    score_trail: [
      { date: '2026-10-15', score: 0.62, band: 'strong', model_version: '12' },
      { date: '2026-10-16', score: 0.64, band: 'strong', model_version: '12' },
    ],
    score_band: 'strong',
    last_score: 0.64,
  }
}

/** The Testing book: its own practice money, nothing bought yet. */
const testerSummary = {
  ...portfolioSummary,
  measured_since: '2026-10-15',
  starting_capital: 100_000,
  total_value: 100_000,
  cash: 100_000,
  holdings_value: 0,
  unrealized_pnl: 0,
  total_pnl: 0,
  total_return_pct: 0,
  open_positions: 0,
  day_pnl: 0,
  max_drawdown_pct: 0,
  current_drawdown_pct: 0,
  top_movers: [],
}

type Answer = { status?: number; body: unknown }

/** The password the fake sign-in turns down, to test the "wrong password" message. */
export const WRONG_PASSWORD = 'wrong-password'

function answer(role: Role, method: string, path: string, query: URLSearchParams, body: unknown): Answer | undefined {
  const owner = role === 'owner'
  if (method !== 'GET') {
    if (method === 'POST' && path === '/auth/login') {
      const password = (body as { password?: string } | null)?.password
      if (password === WRONG_PASSWORD) return { status: 401, body: { detail: 'Incorrect username or password' } }
      return { body: { access_token: FAKE_TOKEN } }
    }
    // tr3: manual practice buys, owner or tester only (the real server checks the role).
    if (method === 'POST' && path === '/portfolio/tester/buy') {
      if (!owner && role !== 'tester') return { status: 403, body: { detail: 'Only the owner or a tester can make practice test buys.' } }
      const b = (body ?? {}) as { symbol?: string; quantity?: number; cap_tier?: string }
      return { status: 201, body: { position_id: 901, symbol: b.symbol, quantity: b.quantity, entry_price: 1500, cap_tier: b.cap_tier } }
    }
    return { status: 403, body: { detail: 'Changes are switched off in browser tests.' } }
  }

  // Signing in and who you are.
  if (path === '/auth/options') return { body: authOptions }
  if (path === '/auth/me') return { body: owner ? meOwner : role === 'tester' ? meTester : meMember }
  if (path === '/me/plan') return { body: owner ? planOwner : role === 'tester' ? planTester : planMember }
  // What the plan may use, as the server's capability registry says (GET /me/capabilities). A plan with the trademind
  // feature holds trademind.view (the stock profile, candles and the model score trail, D25). The owner and a tester
  // (plans off) are unrestricted.
  if (path === '/me/capabilities') {
    const unrestricted = owner || role === 'tester'
    const features: string[] = unrestricted ? [] : planMember.features
    return {
      body: {
        plan: unrestricted ? 'owner' : 'pro', unrestricted, previewing: false,
        capabilities: { 'trademind.view': { allowed: features.includes('trademind'), reason: null } },
      },
    }
  }

  // Account status is owner-only on the real server too.
  if (path === '/status') return owner ? { body: status } : { status: 403, body: { detail: 'Owner only.' } }
  if (path === '/safety/state') return owner ? { body: safetyState } : { status: 403, body: { detail: 'Owner only.' } }
  if (path === '/risk/limits') return { body: riskLimits }
  if (path === '/safety/risk-events') return owner ? { body: riskEvents.slice(0, Number(query.get('limit') ?? 50)) } : { status: 403, body: { detail: 'Owner only.' } }

  // Plans manager (owner only, like the real /admin API).
  const adminPlan: Record<string, unknown> = { '/admin/switch': adminPlans.switch, '/admin/features': adminPlans.features, '/admin/plans': adminPlans.plans, '/admin/users': adminPlans.users }
  if (path in adminPlan) return owner ? { body: adminPlan[path] } : { status: 403, body: { detail: 'Owner only.' } }

  // Horizon picks (owner only): the side-by-side report, the older lane cards and the 5-day table.
  if (path === '/research/lanes/horizon-report') return owner ? { body: horizonReport } : { status: 403, body: { detail: 'Owner only.' } }
  if (path === '/research/lanes') return owner ? { body: { note: 'Test picks only.', lanes: [] } } : { status: 403, body: { detail: 'Owner only.' } }
  if (path === '/research/lane-picks')
    return owner
      ? { body: { note: 'Test picks only.', lanes: [], summary: { picks: 0, finished: 0, open: 0, wins: 0, mean_net_return: null }, rows: [] } }
      : { status: 403, body: { detail: 'Owner only.' } }

  // Brain (practice mode) and the market clock.
  if (path === '/brain/runs/latest') return { body: brainLatestRun }
  // One market-context record per run (#702): the run's mode and reason plus its key inputs, fictional numbers.
  if (/^\/brain\/runs\/[^/]+\/market$/.test(path)) {
    return {
      body: {
        run_id: brainLatestRun.run_id,
        as_of: brainLatestRun.as_of,
        mode: brainLatestRun.banner.mode,
        reason: brainLatestRun.banner.headline,
        label: 'Reconstructed from stored feeds for this run (not stored at decision time)',
        reconstructed: true,
        run_at_ist: '2026-10-16T18:00+05:30',
        inputs: { index_close: 24512, trend: 'up', volatility: 'normal', breadth_pct: 0.52, fii_net_5d_cr: -820, vix: 13.8 },
        missing: { index_close: false, trend: false, volatility: false, breadth_pct: false, fii_net_5d_cr: false, vix: false },
        feeds: [
          { feed: 'nifty', source: 'NIFTY 50 daily candles', latest_date: '2026-10-16', missing: false, inputs: ['index_close'] },
          { feed: 'vix', source: 'INDIA VIX daily candles', latest_date: '2026-10-16', missing: false, inputs: ['vix'] },
          { feed: 'breadth', source: 'watchlist daily candles', latest_date: '2026-10-16', missing: false, inputs: ['breadth_pct'] },
          { feed: 'fii', source: 'institutional flows (FII net buying)', latest_date: '2026-10-15', missing: false, inputs: ['fii_net_5d_cr'] },
        ],
        not_available: [],
      },
    }
  }
  if (path === '/brain/health') return { body: brainHealth }
  if (path === '/brain/changes') return { body: brainChanges }
  if (path === '/brain/learning') return { body: brainLearning }
  if (path === '/brain/proposals') return { body: [] }
  if (path === '/brain/observatory/score-bands') return owner ? { body: scoreBands } : { status: 403, body: { detail: 'Owner only.' } }
  if (path === '/brain/episodes') return { body: [] }
  if (path === '/brain/runs') return { body: [] }
  // The stock brief the idea card reads its plan details and rupees at stake from (oa12). INFY is the TRADE.
  if (path === '/beginner/stock/INFY') return { body: beginnerStockInfy }
  if (path === '/brain/stage') return owner ? { body: brainStage } : { status: 403, body: { detail: 'Owner only.' } }
  if (path === '/brain/alerts') return owner ? { body: brainAlerts } : { status: 403, body: { detail: 'Owner only.' } }
  if (path === '/brain/approvals') return owner ? { body: [] } : { status: 403, body: { detail: 'Owner only.' } }
  if (path === '/notifications/telegram/status') return { body: { ok: false, bot: null, error: 'Telegram is not set up on this server.' } }
  if (path === '/notifications/alert-settings') return owner ? { body: alertSettings } : { status: 403, body: { detail: 'Only the owner can do this.' } }
  if (path.startsWith('/brain/track/')) {
    const symbol = decodeURIComponent(path.slice('/brain/track/'.length))
    return { body: { symbol, opened_on: null, points: [], band: [] } }
  }
  if (path === '/market/session') return { body: marketSession }
  if (path === '/config/trading-rules') return { body: tradingRules }
  if (path === '/strategies') return { body: strategies }
  // A strategy's signals are open to no plan on the real server: the owner and a tester (plans off) only.
  if (path === '/strategies/1/signals') return owner || role === 'tester' ? { body: strategySignals } : { status: 403, body: { detail: 'Not in your plan.' } }

  // Version 1's picks (Records page) and the watchlist, so the model score wording can be checked there (ux10).
  if (path === '/signals/buy-list') return { body: v1Picks.buyList }
  if (path === '/signals/track-record') return { body: v1Picks.trackRecord }
  if (path === '/instruments/watchlist') {
    return {
      body: ['INFY', 'ITC'].map((s, i) => ({
        id: i + 1,
        instrument_token: 1000 + i,
        tradingsymbol: s,
        name: null,
        exchange: 'NSE',
        instrument_type: 'EQ',
        lot_size: 1,
        tick_size: 0.05,
        is_watchlisted: true,
        is_active: true,
      })),
    }
  }

  // Prices and scores.
  if (path.startsWith('/market-data/candles/')) {
    const symbol = decodeURIComponent(path.slice('/market-data/candles/'.length))
    return { body: candles(symbol, Number(query.get('limit') ?? 66)) }
  }
  if (path.startsWith('/ml/score-trail/')) {
    return { body: scoreTrail(decodeURIComponent(path.slice('/ml/score-trail/'.length))) }
  }

  // Portfolio books: bot (paper), tester (paper), real (owner only, empty).
  if (path === '/portfolio/summary') return { body: query.get('book') === 'tester' ? testerSummary : portfolioSummary }
  if (path === '/portfolio/positions/detailed') {
    const book = query.get('book')
    if (book === 'bot' || book === 'all') return { body: positions }
    if (book === 'real' && !owner) return { status: 403, body: { detail: 'Owner only.' } }
    return { body: [] }
  }
  if (path === '/portfolio/health') {
    const book = query.get('book') ?? 'bot'
    if (book === 'real' && !owner) return { status: 403, body: { detail: 'Owner only.' } }
    const labels: Record<string, string> = { bot: 'Bot (Paper)', tester: 'Testing (Paper)', real: 'My Zerodha (Real)' }
    return {
      body: {
        book,
        book_label: labels[book] ?? book,
        is_real_money: book === 'real',
        account_value: 1_000_000,
        account_value_basis: "The bot's account: shares held plus cash left",
        holdings_checked: book === 'bot' ? 1 : 0,
        rules: ['At most 25% of the account in one sector', 'Stop-loss 4% below the price paid'],
        results_checked: true,
        notes: [],
        issues:
          book === 'bot'
            ? [{ kind: 'past_plan', symbols: ['INFY'], title: 'INFY is on day 16 of a 15-day plan.', detail: 'A reminder to review it.' }]
            : [],
        checked_at: '2026-10-20T10:00:00+05:30',
      },
    }
  }
  if (path === '/portfolio/trades') return { body: [] }
  if (path === '/portfolio/equity-curve') return { body: equityCurve(Number(query.get('days') ?? 180)) }
  if (path === '/portfolio/holdings') return owner ? { body: [] } : { status: 403, body: { detail: 'Owner only.' } }
  if (path === '/portfolio/real/account') return owner ? { body: realAccount.account } : undefined
  if (path === '/portfolio/real/orders-status') return owner ? { body: realAccount.ordersStatus } : undefined
  if (path === '/real-report') return owner ? { body: realAccount.report } : undefined
  if (path === '/real-report/tax') return owner ? { body: realTax } : { status: 403, body: { detail: 'This is a private account.' } }
  // The admin console: the owner has not set up two-step sign-in yet; anyone else is refused (the server does the same).
  if (path === '/admin/mfa') return owner ? { body: { enrolled: false } } : { status: 403, body: { detail: 'Admin only.' } }

  return undefined
}

/** What a person's own sign-up, email links and plan do in the fake backend (private-SaaS journey tests). */
export type SaasOpts = {
  /** Open sign-up is on (GET /auth/options says so). */
  signupOpen?: boolean
  /** Billing routes answer 404 (billing switched off for this environment). */
  billingOff?: boolean
  /** New upgrades are accepted. Default true. */
  checkoutOpen?: boolean
  /** Start with this subscription already in place. */
  subscription?: { status: string; paid_through: string | null; cancel_scheduled: boolean } | null
  /** Sign-in answers 403 "Please verify your email first". */
  unverified?: boolean
  /** Account deletion: omit for "switch off" (every deletion route answers 404); give a status to switch it on. */
  deletion?: { status: 'pending' | 'scheduled' | 'cancelled' | null; scheduled_for?: string | null }
}

export const VALID_LINK_TOKEN = 'good-link-token'
export const PAID_THROUGH = '2026-12-14T10:00:00+00:00'

export const DELETION_DATE = '2026-11-25T10:00:00+00:00'
export const BILLING_FAIL_TOKEN = 'billing-fail-token'
export const DELETION_PASSWORD = 'purple tractor eats seven cold noodles'

type SaasState = {
  sub: NonNullable<SaasOpts['subscription']> | null
  calls: string[]
  del: NonNullable<SaasOpts['deletion']> | null
}

function saasAnswer(opts: SaasOpts, st: SaasState, method: string, path: string, body: unknown): Answer | undefined {
  const b = (body ?? {}) as Record<string, string | undefined>
  st.calls.push(`${method} ${path}`)
  if (method === 'GET' && path === '/auth/options') {
    return opts.signupOpen ? { body: { signup_allowed: true, invites: true, google: false } } : undefined
  }
  if (method === 'POST' && path === '/auth/login' && opts.unverified) {
    return { status: 403, body: { detail: 'Please verify your email first' } }
  }
  if (method === 'POST' && path === '/auth/register') {
    // Same answer for a new and an existing address, and never a token.
    return { status: 201, body: { message: 'If this email can be used, we have sent you a message with the next steps.' } }
  }
  if (method === 'POST' && path === '/auth/verify-email') {
    return b.token === VALID_LINK_TOKEN
      ? { body: { message: 'Your email is confirmed. You can sign in.' } }
      : { status: 400, body: { detail: 'This link is not valid any more. Please ask for a new one.' } }
  }
  if (method === 'POST' && path === '/auth/resend-verification') {
    return { body: { message: 'If that email belongs to an account that still needs confirming, we have sent a new link.' } }
  }
  if (method === 'POST' && path === '/auth/forgot-password') {
    return { body: { message: 'If that email belongs to an account, we have sent a link to reset the password.' } }
  }
  if (method === 'POST' && path === '/auth/reset-password') {
    if (b.token !== VALID_LINK_TOKEN) return { status: 400, body: { detail: 'This link is not valid any more. Please ask for a new one.' } }
    return { body: { message: 'Your password has been changed. Please sign in.' } }
  }

  if (path.startsWith('/account/')) {
    const notFound = { status: 404, body: { detail: 'Not found' } }
    if (method === 'POST' && path === '/account/deletion/cancel') {
      if (b.token !== VALID_LINK_TOKEN) return { status: 400, body: { detail: 'This link is not valid any more.' } }
      st.del = { status: 'cancelled', scheduled_for: null }
      return { body: { message: 'Your account is kept. You can sign in again. Start Pro again if you had it.' } }
    }
    if (!st.del) return notFound
    if (method === 'GET' && path === '/account/deletion') {
      return { body: { enabled: true, protected: false, grace_days: 14, status: st.del.status, scheduled_for: st.del.scheduled_for ?? null } }
    }
    if (method === 'POST' && path === '/account/deletion/request') {
      if (!b.password) return { status: 400, body: { detail: 'Enter your password to confirm it is you.' } }
      if (b.password !== DELETION_PASSWORD) return { status: 400, body: { detail: 'That password is not right.' } }
      st.del = { status: 'pending', scheduled_for: null }
      return { body: { message: 'We have emailed you a link. Open it to confirm. Nothing is deleted until you do.' } }
    }
    if (method === 'POST' && path === '/account/deletion/confirm') {
      if (b.token === BILLING_FAIL_TOKEN) {
        return { status: 502, body: { detail: 'We could not cancel your Pro subscription just now, so nothing has been changed. Please try the link again in a few minutes.' } }
      }
      if (b.token !== VALID_LINK_TOKEN) return { status: 400, body: { detail: 'This link is not valid any more.' } }
      st.del = { status: 'scheduled', scheduled_for: DELETION_DATE }
      return { body: { message: 'Your account will be deleted on 25 Nov 2026. You are signed out. Use the link we emailed to keep it.', scheduled_for: DELETION_DATE } }
    }
    if (method === 'GET' && path === '/account/export') return { body: { profile: { email: 'asha@example.test' }, watchlist: [] } }
    return undefined
  }

  if (!path.startsWith('/billing')) return undefined
  if (opts.billingOff) return { status: 404, body: { detail: 'Not found' } }
  const entitled = st.sub && (st.sub.status === 'active' || (st.sub.status === 'cancelled' && st.sub.cancel_scheduled))
  if (method === 'GET' && path === '/billing/plans') {
    return {
      body: {
        plans: [
          { key: 'free', name: 'Free', features: {} },
          { key: 'pro', name: 'Pro', features: {}, price: { amount_paise: 49900, currency: 'INR', interval: 'monthly' } },
        ],
        provider: 'fake',
        sandbox: true,
        checkout_open: opts.checkoutOpen ?? true,
      },
    }
  }
  if (method === 'GET' && path === '/billing/me') {
    return {
      body: {
        plan: entitled ? 'pro' : 'free',
        stored_plan: 'free',
        complimentary: false,
        provider: 'fake',
        sandbox: true,
        subscription: st.sub
          ? { provider: 'fake', ...st.sub, cancelled_at: null }
          : null,
      },
    }
  }
  if (method === 'POST' && path === '/billing/checkout') {
    st.sub = { status: 'created', paid_through: null, cancel_scheduled: false }
    return {
      body: {
        provider: 'fake',
        subscription_id: 'sub_fake_1',
        key_id: null,
        completion_url: '/billing/fake/simulate',
        completion_token: 'sub_fake_1',
        price: { amount_paise: 49900, currency: 'INR', interval: 'monthly' },
      },
    }
  }
  if (method === 'POST' && path === '/billing/fake/simulate') {
    st.sub = { status: 'active', paid_through: PAID_THROUGH, cancel_scheduled: false }
    return { body: { subscription: { provider: 'fake', ...st.sub, cancelled_at: null } } }
  }
  if (method === 'POST' && path === '/billing/cancel') {
    if (!st.sub) return { status: 404, body: { detail: 'You have no subscription to cancel.' } }
    st.sub = { ...st.sub, cancel_scheduled: true }
    return { body: { subscription: { provider: 'fake', ...st.sub, cancelled_at: null } } }
  }
  return undefined
}

export type MockApi = {
  /** Paths the app asked for that this fake backend does not know (answered 404). Useful when adding a page. */
  saasCalls: string[]
  /** Paths the app asked for that this fake backend does not know (answered 404). Useful when adding a page. */
  unmocked: string[]
}

/**
 * Serve the fake backend for this page. With `signedIn`, the browser starts with a (fake) saved sign-in, so the
 * app opens straight into TradeMind; without it, the sign-in screen shows first.
 */
export async function mockApi(
  page: Page,
  opts: { role?: Role; signedIn?: boolean; tourSeen?: boolean; saas?: SaasOpts } = {},
): Promise<MockApi> {
  const role = opts.role ?? 'owner'
  const saasOpts = opts.saas ?? {}
  const saasState: SaasState = { sub: saasOpts.subscription ?? null, calls: [], del: saasOpts.deletion ?? null }
  const state: MockApi = { unmocked: [], saasCalls: saasState.calls }

  // The first-time tour opens by itself for an account that has not seen it, and would cover every journey.
  // Mark it seen for both fake accounts unless a test is about the tour (tour.spec.ts passes tourSeen: false).
  if (opts.tourSeen ?? true) {
    await page.addInitScript((keys) => keys.forEach((k) => localStorage.setItem(k, '1')), [
      TOUR_KEY_PREFIX + meOwner.username,
      TOUR_KEY_PREFIX + meMember.username,
      TOUR_KEY_PREFIX + meTester.username,
    ])
  }

  if (opts.signedIn ?? true) {
    await page.addInitScript(
      ([key, token]) => {
        // Only on the first load: a test that logs out must stay logged out after the reload.
        if (!sessionStorage.getItem('e2e.seeded')) {
          sessionStorage.setItem('e2e.seeded', '1')
          localStorage.setItem(key!, token!)
        }
      },
      [TOKEN_STORAGE, FAKE_TOKEN],
    )
  }

  // A predicate, not a '**/api/**' glob: the glob would also catch the app's own source files (src/api/...).
  await page.route(
    (url) => url.pathname.startsWith('/api/v1/'),
    async (route: Route) => {
      const req = route.request()
      const url = new URL(req.url())
      const path = url.pathname.slice('/api/v1'.length)
      let body: unknown = null
      try {
        body = req.postDataJSON()
      } catch {
        /* no JSON body */
      }
      const found = saasAnswer(saasOpts, saasState, req.method(), path, body) ?? answer(role, req.method(), path, url.searchParams, body)
      if (!found) state.unmocked.push(`${req.method()} ${path}`)
      const reply = found ?? { status: 404, body: { detail: 'Not found (not in the browser-test fixtures).' } }
      await route.fulfill({ status: reply.status ?? 200, contentType: 'application/json', body: JSON.stringify(reply.body) })
    },
  )
  return state
}
