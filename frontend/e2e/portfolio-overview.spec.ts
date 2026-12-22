// The paper portfolio overview (New look): the owner's /trademind/overview and a member's /trademind/portfolio are the
// same screen (PortfolioNew). Top to bottom: the money, the holding that needs a decision, tonight's read on every
// held stock, sectors against the cap, room for new trades, the safety net and the value chart. Display only: it
// buys, sells and changes nothing. Every figure comes from the server or the brain's stored run; a refusal or a
// failure says so instead of guessing. Fake backend only, fictional paper figures.
import type { Page } from '@playwright/test'

import brainRun from './fixtures/brain-latest-run.json' with { type: 'json' }
import fixturePositions from './fixtures/positions.json' with { type: 'json' }
import riskLimits from './fixtures/risk-limits.json' with { type: 'json' }
import status from './fixtures/status.json' with { type: 'json' }
import { mockApi, type Role } from './support/mockApi'
import { expect, openPage, test } from './support/test'

const json = (body: unknown, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) })
type Answer = { status?: number; body: unknown }

/** The bot's two paper stocks, with today's score as the server serves it (score_now / score_change). */
const POSITIONS = [
  { ...fixturePositions[0], unrealized_pnl_pct: 0.0312, score_now: 0.66, score_change: -1, score_change_state: 'ok' },
  { ...fixturePositions[1], unrealized_pnl_pct: -0.0129, score_now: 0.49, score_change: null, score_change_state: 'new_model' },
]

/** The equity curve with the account `fallPct` below its peak on the last day. */
function curve(n: number, fallPct = 0) {
  return Array.from({ length: n }, (_, i) => ({
    date: new Date(Date.UTC(2026, 9, 1 + i)).toISOString().slice(0, 10),
    total_value: 980_000 + i * 10,
    cash: 958_000,
    holdings_value: 22_000,
    day_pnl: 10,
    drawdown_pct: i === n - 1 ? fallPct / 100 : 0,
    open_positions: 2,
  }))
}

type Over = Partial<Record<'summary' | 'positions' | 'limits' | 'safety' | 'status' | 'trades' | 'equity' | 'run', Answer>>
const PATHS: Record<keyof Over, string> = {
  summary: '/api/v1/portfolio/summary',
  positions: '/api/v1/portfolio/positions/detailed',
  limits: '/api/v1/risk/limits',
  safety: '/api/v1/safety/state',
  status: '/api/v1/status',
  trades: '/api/v1/portfolio/trades',
  equity: '/api/v1/portfolio/equity-curve',
  run: '/api/v1/brain/runs/latest',
}

/** The shared fake backend, with this screen's own positions and value history, plus any answer replaced. Records
 *  every request that is not a read. */
async function setup(page: Page, role: Role = 'owner', over: Over = {}) {
  await mockApi(page, { role })
  const writes: string[] = []
  page.on('request', (r) => {
    if (r.url().includes('/api/v1/') && r.method() !== 'GET') writes.push(`${r.method()} ${new URL(r.url()).pathname}`)
  })
  const answers: Over = { positions: { body: POSITIONS }, equity: { body: curve(15) }, ...over }
  for (const [k, a] of Object.entries(answers) as [keyof Over, Answer][]) {
    await page.route((u) => u.pathname === PATHS[k], (r) => r.fulfill(json(a.body, a.status ?? 200)))
  }
  return writes
}

const section = (page: Page, id: string) => page.getByTestId(id)
const card = (page: Page, symbol: string) => section(page, 'held-table').locator('a.tmn-w2-hcard').filter({ has: page.locator('b', { hasText: new RegExp(`^${symbol}$`) }) })
const rule = (page: Page, key: string) => section(page, 'safety-net').locator(`li[data-key="${key}"]`)

async function openOverview(page: Page, path = '/trademind/overview') {
  await openPage(page, path)
  await expect(page.locator('[data-page="portfolio-new"]')).toBeVisible()
}

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
})

test.describe('Paper portfolio overview', () => {
  test('owner: the money, the holding that needs a decision and tonight’s read on each stock', async ({ page }) => {
    const writes = await setup(page)
    await openOverview(page)
    await expect(page.getByRole('heading', { name: 'My Portfolio Paper' })).toBeVisible()

    // 21,340 of 9,80,002 invested is 2%; cash is the other 98%.
    await expect(section(page, 'money').locator('.tmn-card')).toHaveText([
      '₹9,80,002Total value · Paper',
      '2%Invested · ₹21,340',
      '98%Cash · ₹9,58,662',
      '2Stocks held',
    ])

    // RELIANCE is MONITOR tonight, so it needs a decision; TCS (HOLD) does not.
    const attn = section(page, 'needs-decision').getByRole('link')
    await expect(attn).toHaveCount(1)
    await expect(attn).toContainText('RELIANCE needs a decision. The brain says MONITOR: Price slipped below its 10-day average.')
    await expect(attn).toHaveAttribute('href', '/trademind/stock/RELIANCE')

    const held = section(page, 'held-table')
    await expect(held).toContainText('Your stocks — tonight’s read')
    await expect(held).toContainText('1 HOLD · 1 MONITOR')

    const tcs = card(page, 'TCS')
    await expect(tcs).toHaveAttribute('data-tone', 'up')
    await expect(tcs).toContainText('IT')
    await expect(tcs.locator('.tm-tag').first()).toHaveText('HOLD')
    await expect(tcs.locator('.tmn-w2-hcard-pct')).toHaveText('+3.1%')
    await expect(tcs).toContainText('+₹336 · 3 × ₹3,912.00')
    await expect(tcs).toContainText('Plan is working: price is above entry.')
    await expect(tcs.locator('.tmn-w2-hcard-score')).toHaveText('66▼1')

    const rel = card(page, 'RELIANCE')
    await expect(rel).toHaveAttribute('data-tone', 'down')
    await expect(rel.locator('.tmn-w2-hcard-pct')).toHaveText('−1.3%')
    await expect(rel).toContainText('−₹126 · 7 × ₹1,372.00')
    // A newer model: labelled, not compared with yesterday.
    await expect(rel.locator('.tmn-w2-hcard-score')).toHaveText('49new model')

    await rel.click()
    await expect(page).toHaveURL(/\/trademind\/stock\/RELIANCE$/)
    expect(writes).toEqual([])
  })

  test('owner: the sort buttons reorder the stocks and show the direction', async ({ page }) => {
    await setup(page)
    await openOverview(page)
    const group = page.getByRole('group', { name: 'Sort your stocks' })
    await expect(group.getByRole('button')).toHaveText(['Gain / loss', 'Score', 'Tonight’s read', 'A – Z'])
    const names = section(page, 'held-table').locator('a.tmn-w2-hcard b').filter({ hasText: /^[A-Z]+$/ })
    await expect(names).toHaveText(['TCS', 'RELIANCE'])

    const az = group.getByRole('button', { name: /A – Z/ })
    await az.click()
    await expect(az).toHaveAttribute('aria-pressed', 'true')
    await expect(az).toHaveText('A – Z ↑')
    await expect(names).toHaveText(['RELIANCE', 'TCS'])
    await az.click()
    await expect(az).toHaveText('A – Z ↓')
    await expect(names).toHaveText(['TCS', 'RELIANCE'])

    const gain = group.getByRole('button', { name: /Gain \/ loss/ })
    await gain.click()
    await expect(az).toHaveAttribute('aria-pressed', 'false')
    await expect(names).toHaveText(['TCS', 'RELIANCE'])
    await gain.click()
    await expect(names).toHaveText(['RELIANCE', 'TCS'])
  })

  test('owner: sectors, the room for new trades and the safety net use the account’s own limits', async ({ page }) => {
    await setup(page)
    await openOverview(page)

    const sectors = section(page, 'sectors')
    await expect(sectors).toContainText('Bars measured against the 25% limit')
    await expect(sectors.locator('.tmn-w2-sector-name')).toHaveText(['IT', 'Energy'])
    await expect(sectors.locator('.tmn-w2-sector').first().getByRole('link')).toHaveAttribute('href', '/trademind/stock/TCS')
    await expect(sectors.locator('.tmn-w2-sector').nth(1).getByRole('link')).toHaveAttribute('href', '/trademind/stock/RELIANCE')

    const room = section(page, 'room')
    await expect(room.locator('.tmn-w2-state')).toHaveText('Room left')
    await expect(room).toContainText('The market is not limiting how much is invested right now (normal market).')
    await expect(room).toContainText('2 of 5 stock places in use at this account size.')

    const expected: [string, string, string][] = [
      ['stop', 'Sell if a stock falls 4% below its buy price', 'Every trade'],
      ['half', 'Sell half at +5%, the rest at the +8% target', 'On'],
      ['days', 'Sell within 15 trading days', 'Every trade'],
      ['drawdown', 'Stop all new buys if the account falls 15% from its peakNow 0.0% below its peak.', 'On'],
      ['sector', 'At most 25% of the account in one sector', 'On'],
      ['careful', 'In a careful market, less of the account is investedNot limiting now (Normal market).', 'On'],
      ['switch', 'Owner’s stop switch for new buysNew buys are allowed.', 'On'],
      ['data', 'Bad or old prices never make a decision bolder', 'Every trade'],
      ['paper', 'The bot uses paper money only; real orders are off', 'On'],
    ]
    await expect(section(page, 'safety-net').locator('li')).toHaveCount(expected.length)
    for (const [key, text, state] of expected) {
      await expect(rule(page, key).locator('.tmn-grow')).toHaveText(text)
      await expect(rule(page, key).locator('.tmn-w2-state')).toHaveText(state)
    }
    await expect(page.getByText('Add practice money')).toBeVisible()
  })

  test('owner: a careful market, no room, the stop switch, a deep fall and a server not in paper mode all show', async ({ page }) => {
    await setup(page, 'owner', {
      limits: {
        body: {
          ...riskLimits, deployable_fraction: 0.6, plain_regime: 'Careful market', deployable_ceiling_inr: 588_001,
          invested_inr: 600_000, room_inr: 0, scale_out_enabled: false, sector_rule: 'one_per_sector',
        },
      },
      safety: { body: { new_entries_enabled: false, exits_enabled: true, halt_reason: 'paused for a review', halted_at: null, halted_by: 'owner' } },
      // Not in paper mode, with live trading still off (live on would put the whole-app warning first).
      status: { body: { ...status, trading_mode: 'other' } },
      equity: { body: curve(15, 16.4) },
    })
    await openOverview(page)

    const room = section(page, 'room')
    await expect(room).toHaveAttribute('data-full', 'true')
    await expect(room.locator('.tmn-w2-state')).toHaveText('No money room')
    await expect(room).toContainText(
      'Money room: in this market (careful market) the bot may have at most 60% of the account invested (₹5,88,001). It has ₹6,00,000 invested, so new buys wait.',
    )
    await expect(room.locator('.tmn-w2-track')).toHaveAttribute('aria-label', '102% of the money room used')

    await expect(rule(page, 'half').locator('.tmn-grow')).toContainText('Off at this account size: the whole position is sold at +8% or at the stop.')
    await expect(rule(page, 'half').locator('.tmn-w2-state')).toHaveText('Off')
    await expect(rule(page, 'drawdown').locator('.tmn-grow')).toContainText('Now 16.4% below its peak.')
    await expect(rule(page, 'drawdown').locator('.tmn-w2-state')).toHaveText('Paused')
    await expect(rule(page, 'sector').locator('.tmn-grow')).toContainText('At most one stock in each sector')
    await expect(rule(page, 'careful').locator('.tmn-grow')).toHaveText('Careful market: at most 60% of the account invested')
    await expect(rule(page, 'switch').locator('.tmn-grow')).toContainText('New buys are paused: paused for a review')
    await expect(rule(page, 'switch').locator('.tmn-w2-state')).toHaveText('Paused')
    await expect(rule(page, 'paper').locator('.tmn-grow')).toContainText('The server is not in paper mode. Check before trusting any figure here.')
    await expect(rule(page, 'paper').locator('.tmn-w2-state')).toHaveText('Check')
    await expect(section(page, 'sectors')).toContainText('One stock per sector at this account size')
  })

  test('owner: a stock with no price, a sell waiting for review and the latest sells', async ({ page }) => {
    await setup(page, 'owner', {
      positions: {
        body: [
          { ...POSITIONS[0], has_price: false, price_as_of: '2026-10-15T09:55:00Z', sell_status: 'SELL review required' },
          { ...POSITIONS[1], current_price: null, unrealized_pnl: null, unrealized_pnl_pct: null, score_now: null },
        ],
      },
      trades: {
        body: [{
          id: 91, symbol: 'ITC', mode: 'paper', quantity: 10, entry_price: 400, exit_price: 432, entry_at: '2026-10-01T04:00:00Z',
          exit_at: '2026-10-09T09:30:00Z', holding_days: 6, gross_pnl: 320, charges: 10, net_pnl: 310, return_pct: 0.08,
          exit_reason: 'target', exit_reason_label: 'Hit the +8% target', sell_label: 'PAPER SELL executed', book_label: 'Bot',
          is_win: true, stop_loss: 384, take_profit: 432, entry_confidence: 0.6, last_confidence: 0.6, strategy_name: null,
          cap_tier: 'large', price_5d_after_exit: null, return_5d_after_exit: null, price_15d_after_exit: null, return_15d_after_exit: null,
        }],
      },
    })
    await openOverview(page)
    const tcs = card(page, 'TCS')
    await expect(tcs.locator('.tmn-w2-hcard-pct')).toHaveText('Price unavailable · last price 15 Oct 15:25 IST')
    await expect(tcs.getByTestId('sell-status')).toHaveText('SELL review required')
    await expect(tcs.getByTestId('sell-status').locator('.tm-tag')).toHaveClass(/tm-tag-red/)
    const rel = card(page, 'RELIANCE')
    await expect(rel).toHaveAttribute('data-tone', 'none')
    await expect(rel.locator('.tmn-w2-hcard-money')).toContainText('7 shares')
    await expect(rel.locator('.tmn-w2-hcard-score')).toHaveText('Score not available')

    const sells = section(page, 'bot-sells')
    await expect(sells).toContainText('ITC')
    await expect(sells).toContainText('2026-10-09')
  })

  test('owner: the value chart draws from the history and can look further back; short history says so', async ({ page }) => {
    await setup(page)
    await openOverview(page)
    const chart = section(page, 'value-chart')
    const range = chart.getByRole('group', { name: 'How far back' })
    await expect(range.getByRole('button')).toHaveText(['1M', '3M', 'Since start'])
    await expect(range.getByRole('button', { name: '1M' })).toHaveAttribute('aria-pressed', 'true')
    await expect(chart.locator('svg').first()).toBeVisible()
    await range.getByRole('button', { name: 'Since start' }).click()
    await expect(range.getByRole('button', { name: 'Since start' })).toHaveAttribute('aria-pressed', 'true')
    await expect(range.getByRole('button', { name: '1M' })).toHaveAttribute('aria-pressed', 'false')

    await page.unrouteAll({ behavior: 'ignoreErrors' })
    await setup(page, 'owner', { equity: { body: curve(1) } })
    await openOverview(page)
    await expect(section(page, 'value-chart')).toContainText('Not enough days of history yet to draw a chart.')
  })

  test('owner: nothing held, and failed answers each say so instead of showing numbers', async ({ page }) => {
    await setup(page, 'owner', { positions: { body: [] }, run: { body: { ...brainRun, decisions: brainRun.decisions.filter((d) => d.kind !== 'holding') } } })
    await openOverview(page)
    await expect(section(page, 'held-table').locator('[data-state="empty"]')).toHaveText('The bot holds no paper shares right now.')
    await expect(section(page, 'needs-decision')).toHaveCount(0)

    await page.unrouteAll({ behavior: 'ignoreErrors' })
    const boom = { status: 500, body: { detail: 'boom' } }
    await setup(page, 'owner', { positions: boom, run: boom, summary: boom, equity: boom })
    await openOverview(page)
    await expect(section(page, 'held-table').locator('[data-state="empty"]')).toHaveText('The held stocks could not be loaded.')
    await expect(section(page, 'money')).toHaveCount(0)
    await expect(section(page, 'value-chart').locator('svg')).toHaveCount(0)
    await expect(page.getByText('₹9,80,002')).toHaveCount(0)
  })

  test('member: the bot portfolio, read only, without the owner’s limits, stop switch or add-money card', async ({ page }) => {
    const writes = await setup(page, 'member')
    await openOverview(page, '/trademind/portfolio')
    await expect(page.getByRole('heading', { name: 'Bot portfolio Paper' })).toBeVisible()
    await expect(page.getByText('The bot’s paper portfolio, read only')).toBeVisible()
    await expect(card(page, 'TCS')).toBeVisible()

    // Sectors from the positions themselves: 11,736 of 9,80,002 is 1%.
    await expect(section(page, 'sectors').locator('.tmn-w2-sector-name')).toHaveText(['IT', 'Energy'])
    await expect(section(page, 'sectors')).toContainText('Bars measured against the 25% limit')

    // No owner-only numbers: every rule is shown as applying to every trade, and there is no stop switch.
    await expect(section(page, 'safety-net').locator('li .tmn-w2-state')).toHaveText(Array(8).fill('Every trade'))
    await expect(rule(page, 'switch')).toHaveCount(0)
    await expect(rule(page, 'paper').locator('.tmn-grow')).toHaveText('The bot uses paper money only; real money is the owner’s decision')
    await expect(section(page, 'safety-net')).toContainText('The account’s own limits and its current fall from its peak are shown to the owner only.')
    await expect(section(page, 'room')).toContainText('The brain’s last run found nothing held back by the account’s limits.')
    await expect(section(page, 'room').locator('.tmn-w2-state')).toHaveCount(0)
    await expect(page.getByText('Add practice money')).toHaveCount(0)
    expect(writes).toEqual([])
  })

  test('member: refused figures are said once, quietly, and the brain’s read still shows', async ({ page }) => {
    const no = { status: 403, body: { detail: 'Not in your plan.' } }
    await setup(page, 'member', { positions: no, summary: no, equity: no })
    await openOverview(page, '/trademind/portfolio')
    await expect(page.getByText('The bot’s money figures are not included for your account.')).toBeVisible()
    await expect(section(page, 'held-table')).toContainText('The bot’s stocks — tonight’s read')
    await expect(section(page, 'held-table')).toContainText('Quantities and prices are not included for your account; the brain’s read is.')
    await expect(card(page, 'RELIANCE').locator('.tm-tag').first()).toHaveText('MONITOR')
    await expect(card(page, 'RELIANCE').locator('.tmn-w2-hcard-money')).toHaveCount(0)
    await expect(page.getByRole('group', { name: 'Sort your stocks' }).getByRole('button')).toHaveText(['Tonight’s read', 'A – Z'])
    await expect(page.getByText('The value history is not included for your account.')).toBeVisible()
  })

  test('at 375 px the page does not scroll sideways', async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 800 })
    await setup(page)
    await openOverview(page)
    await expect(card(page, 'TCS')).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  })
})
