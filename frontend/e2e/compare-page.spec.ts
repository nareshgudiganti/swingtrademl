// Stock Compare (/trademind/compare, owner only), in a real browser on the New look: pick up to three stocks and see
// how far each price moved over a week to five years. Every number comes from GET /compare (stored daily closes);
// "not enough history" is shown as a dash, never guessed; the verdict stays on each stock's own page. Price changes
// only: nothing here is advice or trades. Fake backend only.
import type { Page } from '@playwright/test'

import type { CompareStock, CompareView, Instrument } from '../src/api/types'
import { mockApi, type Role } from './support/mockApi'
import { expect, openPage, test } from './support/test'

const json = (body: unknown, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) })
const PERIODS = ['1W', '1M', '3M', '6M', '1Y', '5Y']

const ok = (symbol: string, name: string, returns: Record<string, number | null>): CompareStock => ({
  symbol, name, state: 'ok', as_of: '2026-12-21', last_close: 1000, returns,
})
const STOCKS: Record<string, CompareStock> = {
  INFY: ok('INFY', 'Infosys (fictional test name)', { '1W': 1.23, '1M': -2.5, '3M': 8.94, '6M': 12, '1Y': 20.5, '5Y': null }),
  TCS: ok('TCS', 'TCS (fictional test name)', { '1W': -0.4, '1M': 0, '3M': -5.83, '6M': 3.1, '1Y': 25.75, '5Y': 110 }),
  ITC: ok('ITC', 'ITC (fictional test name)', { '1W': 0.5, '1M': 1, '3M': 8.94, '6M': 4, '1Y': 6, '5Y': 40 }),
  LT: { symbol: 'LT', name: 'L&T (fictional test name)', state: 'no_history', as_of: null, last_close: null, returns: {} },
}
const unknown = (symbol: string): CompareStock => ({ symbol, name: null, state: 'unknown', as_of: null, last_close: null, returns: {} })

const instrument = (tradingsymbol: string, name: string): Instrument =>
  ({ id: tradingsymbol.length, instrument_token: 1, tradingsymbol, name, exchange: 'NSE', instrument_type: 'EQ', lot_size: 1, tick_size: 0.05, is_watchlisted: false, is_active: true }) as Instrument
const SEARCHABLE = [instrument('INFY', 'Infosys (fictional test name)'), instrument('TCS', 'TCS (fictional test name)'), instrument('ITC', 'ITC (fictional test name)')]

type Opts = { compareFails?: boolean; searchFails?: boolean }

/** GET /compare built from the symbols asked for, and the stock search; records every compare request. */
async function setup(page: Page, role: Role = 'owner', o: Opts = {}) {
  await mockApi(page, { role })
  const asked: string[] = []
  await page.route(
    (u) => u.pathname === '/api/v1/compare',
    (r) => {
      const symbols = new URL(r.request().url()).searchParams.get('symbols') ?? ''
      asked.push(symbols)
      if (o.compareFails) return r.fulfill(json({ detail: 'boom' }, 500))
      const view: CompareView = { periods: PERIODS, stocks: symbols.split(',').filter(Boolean).map((s) => STOCKS[s] ?? unknown(s)) }
      return r.fulfill(json(view))
    },
  )
  await page.route(
    (u) => u.pathname === '/api/v1/instruments',
    (r) => {
      if (o.searchFails) return r.fulfill(json({ detail: 'boom' }, 500))
      const q = (new URL(r.request().url()).searchParams.get('search') ?? '').toUpperCase()
      return r.fulfill(json(SEARCHABLE.filter((i) => i.tradingsymbol.startsWith(q))))
    },
  )
  return asked
}

const cmp = (page: Page) => page.locator('[data-page="compare"]')
const search = (page: Page) => cmp(page).getByRole('searchbox', { name: 'Search a stock' })
const card = (page: Page, symbol: string) => page.getByTestId(`compare-card-${symbol}`)

async function openCompare(page: Page, query = '') {
  await openPage(page, `/trademind/compare${query}`)
  await expect(page.getByRole('heading', { name: 'Compare stocks' })).toBeVisible()
}

async function pick(page: Page, typed: string, symbol: string) {
  await search(page).fill(typed)
  await cmp(page).getByRole('option').filter({ hasText: symbol }).getByRole('button').click()
}

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
})

test.describe('Stock Compare', () => {
  test('owner: nothing picked yet asks for stocks and reads nothing', async ({ page }) => {
    const asked = await setup(page)
    await openCompare(page)
    await expect(page.getByTestId('compare-empty')).toHaveText('Search for two or three stocks above to compare them.')
    await expect(cmp(page).getByText('Price changes only. This is not advice to buy or sell.')).toBeVisible()
    expect(asked).toEqual([])
  })

  test('owner: picks two stocks by search; each card shows its moves, a dash where history is short, and a link to its page', async ({ page }) => {
    const asked = await setup(page)
    await openCompare(page)
    await pick(page, 'INF', 'INFY')
    await expect(page).toHaveURL(/\/trademind\/compare\?s=INFY$/)
    await pick(page, 'TC', 'TCS')
    await expect(page).toHaveURL(/\/trademind\/compare\?s=INFY%2CTCS$/)
    // The link changes first and the comparison is asked for on the next render, so wait for the request rather
    // than checking at the instant the URL changed (that raced on CI, nightly 23 Dec).
    await expect.poll(() => asked).toContain('INFY,TCS')

    const tiles = card(page, 'INFY').locator('.cmp-tile')
    await expect(tiles).toHaveText(['+1.23%1 Week', '-2.50%1 Month', '+8.94%3 Months', '+12.00%6 Months', '+20.50%1 Year', '–5 Years'])
    await expect(page.getByTestId('tile-INFY-3M')).toHaveAttribute('data-tone', 'up')
    await expect(page.getByTestId('tile-INFY-1M')).toHaveAttribute('data-tone', 'down')
    await expect(page.getByTestId('tile-TCS-1M')).toHaveAttribute('data-tone', 'flat')
    await expect(page.getByTestId('tile-INFY-5Y')).toHaveAttribute('data-tone', 'none')
    await expect(card(page, 'INFY')).toContainText('Infosys (fictional test name)')
    await expect(card(page, 'INFY')).toContainText('Closing prices up to 2026-12-21. A dash means we do not have that far back.')

    await card(page, 'TCS').getByRole('link', { name: 'Open TCS for our view ›' }).click()
    await expect(page).toHaveURL(/\/trademind\/stock\/TCS$/)
  })

  test('owner: the summary says who moved most over the chosen period, and only when two stocks have it', async ({ page }) => {
    await setup(page)
    await openCompare(page, '?s=INFY,TCS')
    const line = page.getByTestId('compare-line')
    // Default period: 3 months.
    await expect(page.getByRole('button', { name: '3M' })).toHaveAttribute('aria-pressed', 'true')
    await expect(line).toHaveText('Over the last 3 months, INFY did best (+8.94%) and TCS did worst (-5.83%).')
    await page.getByRole('button', { name: '1Y' }).click()
    await expect(line).toHaveText('Over the last year, TCS did best (+25.75%) and INFY did worst (+20.50%).')
    // Only TCS has five years: no summary rather than a one-stock "winner".
    await page.getByRole('button', { name: '5Y' }).click()
    await expect(line).toHaveCount(0)
  })

  test('owner: two stocks that moved the same say so', async ({ page }) => {
    await setup(page)
    await openCompare(page, '?s=INFY,ITC')
    await expect(page.getByTestId('compare-line')).toHaveText('Over the last 3 months, they moved by the same amount.')
  })

  test('owner: a link with repeats and too many stocks keeps three; the search gives way until one is removed', async ({ page }) => {
    const asked = await setup(page)
    await openCompare(page, '?s=infy,tcs,infy,itc,lt')
    for (const s of ['INFY', 'TCS', 'ITC']) await expect(card(page, s)).toBeVisible()
    await expect(card(page, 'LT')).toHaveCount(0)
    expect(asked).toEqual(['INFY,TCS,ITC'])
    await expect(cmp(page).getByText('That is the most we can compare at once (3). Remove one to add another.')).toBeVisible()
    await expect(search(page)).toHaveCount(0)

    await card(page, 'TCS').getByRole('button', { name: 'Remove TCS' }).click()
    await expect(card(page, 'TCS')).toHaveCount(0)
    await expect(page).toHaveURL(/\?s=INFY%2CITC$/)
    await expect(search(page)).toBeVisible()
  })

  test('owner: a stock with no stored history and an unknown symbol say so in plain words; nothing is guessed', async ({ page }) => {
    await setup(page)
    await openCompare(page, '?s=LT,ZZQX,INFY')
    await expect(card(page, 'LT').getByTestId('compare-no-numbers')).toHaveText(
      'We do not hold price history for LT yet. Only stocks on our watchlist or scanned by a strategy have it.',
    )
    await expect(card(page, 'LT').getByRole('link', { name: 'Open LT for our view ›' })).toBeVisible()
    await expect(card(page, 'ZZQX').getByTestId('compare-no-numbers')).toHaveText('ZZQX is not a stock we know. Check the spelling.')
    await expect(card(page, 'ZZQX').getByRole('link')).toHaveCount(0)
    await expect(card(page, 'ZZQX').locator('.cmp-tile')).toHaveCount(0)
    // Only INFY has numbers: no "best / worst" line.
    await expect(page.getByTestId('compare-line')).toHaveCount(0)
  })

  test('owner: a failed comparison and a failed search each say so', async ({ page }) => {
    await setup(page, 'owner', { compareFails: true, searchFails: true })
    await openCompare(page, '?s=INFY')
    await expect(page.getByTestId('compare-error')).toHaveText('The comparison could not be loaded right now.')
    await search(page).fill('TC')
    await expect(cmp(page).getByText('Search is not available right now')).toBeVisible()
  })

  test('owner: a search that finds nothing says "No stock found"', async ({ page }) => {
    await setup(page)
    await openCompare(page)
    await search(page).fill('QQ')
    await expect(cmp(page).getByText('No stock found')).toBeVisible()
  })

  test('at 375 px three cards fit without sideways page scroll', async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 800 })
    await setup(page)
    await openCompare(page, '?s=INFY,TCS,ITC')
    await expect(card(page, 'ITC')).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  })

  test('member: Compare is owner only; it goes to Discover and reads nothing', async ({ page }) => {
    const asked = await setup(page, 'member')
    await openPage(page, '/trademind/compare?s=INFY,TCS')
    await expect(page).toHaveURL(/\/trademind\/opportunities$/)
    await expect(page.getByRole('heading', { name: 'Compare stocks' })).toHaveCount(0)
    expect(asked).toEqual([])
  })
})
