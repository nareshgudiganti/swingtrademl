// Release flow 1 (docs/ai/ops RC acceptance pack): the stock page's "what is on file" lines and data checks, in a real
// browser, on the New look (the only look users get). Every word comes from the stock-intelligence read
// (GET /ml/stock-intelligence/resolve/{symbol}, then /ml/stock-intelligence/{id}); a missing fact says so and is never
// filled in. Members see the 5-day view only and their own short data checks. Fake backend only.
import type { Page } from '@playwright/test'

import type {
  IntelDataChecks,
  IntelHorizonDetail,
  IntelProfileStates,
  IntelRecord,
  StockIntelligenceDetail,
} from '../src/api/stockIntelligence'
import { mockApi } from './support/mockApi'
import { expect, test } from './support/test'

const SECURITY_ID = 4242
const json = (body: unknown, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) })

function record(h: 5 | 10 | 15, score: number): IntelRecord {
  return {
    source: 'horizon_record',
    provenance: { table: 'horizon_records', id: 900 + h },
    session_date: '2026-10-16',
    horizon_days: h,
    decision: null,
    decision_hidden: true,
    reason: null,
    score,
    model: { id: 2, name: 'e2e-model', version: 'v1', role: 'final' },
    policy_code: null,
    plan: null,
    revision: 1,
    research_only: h !== 5,
    scan_key: null,
    input_cutoff: '2026-10-16',
    due_session: null,
    evidence_status: 'unvalidated',
    evidence_reason: null,
    actionable: false,
    label: 'Watch: not a buy today.',
    age_sessions: 0,
    stale: false,
    lifecycle: null,
  }
}

function horizon(h: 5 | 10 | 15, score: number | null): IntelHorizonDetail {
  return {
    horizon_days: h,
    research_only: h !== 5,
    status: score == null ? 'no_record' : 'recorded',
    latest: score == null ? null : record(h, score),
    latest_is_latest_session: true,
    record_history: [],
    score_history: [],
    outcomes: { research_records: [] },
    truncated: false,
  }
}

function detail(opts: {
  audience: 'owner' | 'member'
  states: IntelProfileStates
  latestBar: string | null
  score: number | null
  checks?: IntelDataChecks | null
}): StockIntelligenceDetail {
  const fiveDay = horizon(5, opts.score)
  return {
    states: opts.states,
    identity: { security_id: SECURITY_ID, symbol: 'INFY', name: 'Infosys', status: 'active' },
    context: {
      state: opts.states.freshness === 'stale' ? 'stale' : 'fresh',
      latest_bar_date: opts.latestBar,
      latest_close: opts.latestBar ? 1490 : null,
      latest_closed_session: '2026-10-16',
      source: 'stored',
    },
    window: { since: '2026-09-17', until: '2026-10-16', max_sessions: 30, limit_per_list: 30 },
    // Members get the 5-day view only: the server leaves 10 and 15 out of the answer.
    horizons: opts.audience === 'member' ? { '5': fiveDay } : { '5': fiveDay, '10': horizon(10, 0.6), '15': horizon(15, 0.5) },
    limitations: ['Fictional test data.'],
    audience: opts.audience,
    data_checks: opts.checks,
  }
}

const quality = (score: number, fresh: boolean, lastBar: string | null) => ({
  symbol: 'INFY',
  as_of: '2026-10-16',
  score,
  fresh,
  last_bar_date: lastBar,
  components: [{ name: 'freshness', score: fresh ? 1 : 0, penalty: fresh ? 0 : 1, ok: fresh }],
})

/** Answer the two stock-intelligence reads, and record every request to them. Registered after mockApi, so these win. */
async function serveIntel(page: Page, answer: { resolve: number; detail?: StockIntelligenceDetail }) {
  const asked: string[] = []
  await page.route(
    (u) => u.pathname.startsWith('/api/v1/ml/stock-intelligence/'),
    (r) => {
      const path = new URL(r.request().url()).pathname
      asked.push(path)
      if (path.includes('/resolve/'))
        return r.fulfill(answer.resolve === 200 ? json({ symbol: 'INFY', security_id: SECURITY_ID }) : json({ detail: 'Not found' }, answer.resolve))
      return r.fulfill(answer.detail ? json(answer.detail) : json({ detail: 'Not found' }, 404))
    },
  )
  return asked
}

async function openStock(page: Page, symbol = 'INFY') {
  await page.goto(`/trademind/stock/${symbol}`)
}

const panel = (page: Page) => page.getByTestId('stock-intel-panel')

test.describe('Stock page, New look: what is on file (flow 1)', () => {
  test.beforeEach(async ({ page }) => page.addInitScript(() => localStorage.setItem('tm-look', 'new')))

  test('owner, covered, fresh and scored: the score as a ranking, fresh prices, and the owner data checks', async ({ page }) => {
    await mockApi(page)
    await serveIntel(page, {
      resolve: 200,
      detail: detail({
        audience: 'owner',
        states: { resolved: 'yes', coverage: 'covered', score: 'available', freshness: 'fresh' },
        latestBar: '2026-10-16',
        score: 0.71,
        checks: { session: '2026-10-16', data_quality: quality(0.92, true, '2026-10-16'), eligibility: { status: 'eligible', reasons: [], details: [] } },
      }),
    })
    await openStock(page)

    await expect(page.getByTestId('state-resolved')).toHaveText('This stock is on the supported list.')
    await expect(page.getByTestId('state-score')).toHaveText(
      'A 5-day score is on file: 71 out of 100 (a ranking number, not a chance of profit).',
    )
    await expect(page.getByTestId('state-freshness')).toHaveText('Prices are up to date (latest: 16 Oct).')
    const checks = page.getByTestId('intel-data-checks')
    await expect(checks).toContainText('Price data quality: 92 out of 100')
    await expect(checks).toContainText('The brain would consider this stock for a new idea.')
    // The owner sees all three horizons, each kept apart.
    for (const h of [5, 10, 15]) await expect(panel(page).getByTestId(`intel-h${h}`)).toBeVisible()
  })

  test('owner, stale prices: says how old they are, and warns about the readings', async ({ page }) => {
    await mockApi(page)
    await serveIntel(page, {
      resolve: 200,
      detail: detail({
        audience: 'owner',
        states: { resolved: 'yes', coverage: 'covered', score: 'available', freshness: 'stale' },
        latestBar: '2026-10-09',
        score: 0.64,
        checks: { session: '2026-10-16', data_quality: quality(0.4, false, '2026-10-09'), eligibility: { status: 'eligible', reasons: [], details: [] } },
      }),
    })
    await openStock(page)

    await expect(page.getByTestId('state-freshness')).toHaveText('Prices are out of date: the latest on file is 9 Oct.')
    await expect(panel(page)).toContainText('Prices for this stock are out of date, so treat the readings with care.')
    await expect(page.getByTestId('intel-data-checks')).toContainText('(the prices are not trusted today)')
  })

  test('owner, no score and no prices: each says so, and quality is "Not available", never 0', async ({ page }) => {
    await mockApi(page)
    await serveIntel(page, {
      resolve: 200,
      detail: detail({
        audience: 'owner',
        states: { resolved: 'yes', coverage: 'covered', score: 'unavailable', freshness: 'no_prices' },
        latestBar: null,
        score: null,
        checks: { session: '2026-10-16', data_quality: null, eligibility: null },
      }),
    })
    await openStock(page)

    await expect(page.getByTestId('state-score')).toHaveText('No 5-day score is on file for this stock in the last 30 trading days.')
    await expect(page.getByTestId('state-freshness')).toHaveText('There are no prices on file for this stock.')
    await expect(page.getByTestId('dq-na')).toHaveText('Price data quality: Not available.')
    await expect(page.getByTestId('elig-na')).toHaveText('Would the brain consider it: Not available.')
    await expect(page.getByTestId('dq')).toHaveCount(0)
  })

  test('member: 5-day view only, the short member checks, and no owner block or Brain line', async ({ page }) => {
    await mockApi(page, { role: 'member' })
    await serveIntel(page, {
      resolve: 200,
      detail: detail({
        audience: 'member',
        states: { resolved: 'yes', coverage: 'covered', score: 'available', freshness: 'stale' },
        latestBar: '2026-10-09',
        score: 0.71,
        checks: {
          audience: 'member',
          session: '2026-10-16',
          data_quality: quality(0, false, '2026-10-09'),
          eligibility: { status: 'not_eligible', reasons: [{ code: 'stale_prices', text: 'Its prices are out of date.' }], details: [] },
        },
      }),
    })
    await openStock(page)

    await expect(panel(page).getByTestId('intel-h5')).toBeVisible()
    await expect(panel(page).getByTestId('intel-h10')).toHaveCount(0)
    await expect(panel(page).getByTestId('intel-h15')).toHaveCount(0)
    await expect(panel(page).getByTestId('intel-brain')).toHaveCount(0)
    await expect(page.getByTestId('intel-data-checks')).toHaveCount(0)

    const member = page.getByTestId('intel-data-checks-member')
    // A real 0 that is out of date keeps its number and says how old the prices are.
    await expect(member).toContainText('Price data quality: 0 out of 100 (out of date: the latest price is from 9 Oct)')
    await expect(member.getByTestId('elig')).toContainText('This stock is not open to new ideas right now.')
    await expect(member.getByTestId('elig-reason')).toHaveText('Its prices are out of date.')
  })

  test('member, not covered: says so plainly', async ({ page }) => {
    await mockApi(page, { role: 'member' })
    await serveIntel(page, {
      resolve: 200,
      detail: detail({
        audience: 'member',
        states: { resolved: 'yes', coverage: 'not_covered', score: 'unavailable', freshness: 'fresh' },
        latestBar: '2026-10-16',
        score: null,
        checks: { audience: 'member', session: '2026-10-16', data_quality: quality(0.9, true, '2026-10-16'), eligibility: { status: 'not_covered', reasons: [], details: [] } },
      }),
    })
    await openStock(page)

    await expect(page.getByTestId('intel-data-checks-member').getByTestId('elig')).toHaveText('This stock is not covered.')
    await expect(page.getByTestId('state-score')).toHaveText('No 5-day score is on file for this stock in the last 30 trading days.')
  })

  test('a stock with no decision in tonight’s run: says so, and still shows what is on file', async ({ page }) => {
    await mockApi(page)
    // Not in the fixture run, so the page asks the brain about it on demand; the brain has no decision for it.
    await page.route(
      (u) => u.pathname === '/api/v1/brain/why/TATAPOWER',
      (r) => r.fulfill(json({ run_id: 'run-2026-10-16', banner: { mode: 'NORMAL', headline: 'Steady.' }, decision: null, trace: [] })),
    )
    await serveIntel(page, {
      resolve: 200,
      detail: detail({
        audience: 'owner',
        states: { resolved: 'yes', coverage: 'covered', score: 'unavailable', freshness: 'fresh' },
        latestBar: '2026-10-16',
        score: null,
        checks: { session: '2026-10-16', data_quality: quality(0.9, true, '2026-10-16'), eligibility: { status: 'eligible', reasons: [], details: [] } },
      }),
    })
    await openStock(page, 'TATAPOWER')

    await expect(page.getByText('The brain made no decision for this stock today, so there is nothing to show.')).toBeVisible()
    await expect(page.getByTestId('state-score')).toHaveText('No 5-day score is on file for this stock in the last 30 trading days.')
    await expect(page.getByTestId('state-freshness')).toHaveText('Prices are up to date (latest: 16 Oct).')
  })

  test('an unknown symbol: says the brain has nothing for it, and asks for no profile', async ({ page }) => {
    await mockApi(page)
    const asked = await serveIntel(page, { resolve: 404 })
    await page.route(
      (u) => u.pathname === '/api/v1/brain/why/ZZQX',
      (r) => r.fulfill(json({ detail: 'Unknown symbol' }, 404)),
    )
    await openStock(page, 'ZZQX')

    await expect(page.getByText('The brain has nothing stored for ZZQX.', { exact: false })).toBeVisible()
    await expect(panel(page)).toHaveCount(0)
    await expect(page.getByTestId('profile-states')).toHaveCount(0)
    expect(asked).toEqual([])
  })

  test('a member without TradeMind in the plan goes back to their own home and never asks for the profile', async ({ page }) => {
    await mockApi(page, { role: 'member' })
    const asked = await serveIntel(page, { resolve: 403 })
    await page.route(
      (u) => u.pathname === '/api/v1/me/plan',
      (r) => r.fulfill(json({ plan: 'free', unrestricted: false, can_manage_plans: false, can_see_real_account: false, plans_enabled: true, brain_enabled: true, previewing: false, features: ['picks', 'regime'], limits: {} })),
    )
    await page.route(
      (u) => u.pathname === '/api/v1/me/capabilities',
      (r) => r.fulfill(json({ plan: 'free', unrestricted: false, previewing: false, capabilities: { 'trademind.view': { allowed: false, reason: 'plan' } } })),
    )
    await openStock(page)

    await expect(page).toHaveURL(/\/home$/)
    await expect(panel(page)).toHaveCount(0)
    expect(asked).toEqual([])
  })
})
