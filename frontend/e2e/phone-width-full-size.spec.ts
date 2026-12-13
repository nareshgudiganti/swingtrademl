// R05-T01: the member TradeMind pages that show lists or tables, at phone width (390 px), with full-size fictional
// data: long lists, 20-character symbols (the longest case) and crore-sized rupee values. Today and Discover are
// already checked with a 120-idea run in m4-screen-acceptance.spec.ts. New look only (the live app shows no other).
// Company names are in the data, but these member pages show only the symbol: the one card that shows a name
// (CompanyCard in src/trademind/stockParts.tsx) reads /beginner/stock, which is owner-only. So the long, no-space
// case is carried by the symbol, and each test checks that exact symbol is on screen.
// Everything here is fictional and layered over the fake backend with page.route (a later route wins).
import type { Page, Route } from '@playwright/test'

import brainLatestRun from './fixtures/brain-latest-run.json' with { type: 'json' }
import portfolioSummary from './fixtures/portfolio-summary.json' with { type: 'json' }
import positionsFixture from './fixtures/positions.json' with { type: 'json' }
import { mockApi } from './support/mockApi'
import { expectFits, openNewLook, PHONE, PHONE_USE } from './support/phoneFit'
import { expect, test } from './support/test'

const pad3 = (i: number) => String(i).padStart(3, '0')
/** 20 characters, no spaces: the longest symbol case. */
const bigSymbol = (i: number) => `FICTOLONGNAMESYMB${pad3(i)}`
/** Long registered names (not shown on member pages today; kept so a page that starts showing them is tested). */
const bigName = (i: number) =>
  i % 3 === 2 ? `FICTOLONGNAMEWITHNOSPACESFORPHONEWIDTH${pad3(i)}` : `Fictional Company With A Very Long Registered Name ${i} Limited`
const STOCK = bigSymbol(1)

const json = (route: Route, body: unknown) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })
const at = (page: Page, path: string, body: (url: URL) => unknown) =>
  page.route((u) => u.pathname === `/api/v1${path}`, (r) => json(r, body(new URL(r.request().url()))))

const day = (i: number) => new Date(Date.UTC(2026, 3, 1) + i * 86_400_000).toISOString().slice(0, 10)

/** Open paper positions with crore-sized values. */
function bigPositions(n: number) {
  const base = positionsFixture[0] as Record<string, unknown>
  return Array.from({ length: n }, (_, i) => ({
    ...base,
    id: 9000 + i,
    symbol: bigSymbol(i),
    name: bigName(i),
    quantity: 98_765,
    entry_price: 1234.55,
    current_price: 1250.1,
    invested: 12_19_29_000,
    current_value: 12_34_56_789,
    unrealized_pnl: 15_27_789,
    unrealized_pnl_pct: 0.0125,
    day_pnl: -1_23_456,
    holding_days: 14,
    sector: 'Fictional Diversified Industrial Conglomerates',
  }))
}

/** Finished paper trades (the Trade shape in src/api/types.ts). */
function bigTrades(n: number) {
  return Array.from({ length: n }, (_, i) => ({
    id: 7000 + i,
    symbol: bigSymbol(i),
    mode: 'paper',
    quantity: 98_765,
    entry_price: 1234.55,
    exit_price: i % 2 ? 1333.3 : 1185.15,
    entry_at: `${day(i)}T04:00:00Z`,
    exit_at: `${day(i + 9)}T09:45:00Z`,
    holding_days: 9,
    gross_pnl: i % 2 ? 97_53_000 : -48_79_000,
    charges: 1_23_456,
    net_pnl: i % 2 ? 96_29_544 : -50_02_456,
    return_pct: i % 2 ? 0.08 : -0.04,
    exit_reason: i % 2 ? 'target' : 'stop_loss',
    exit_reason_label: i % 2 ? 'Reached the +8% target' : 'Stopped out at the 4% stop-loss',
    sell_label: 'PAPER SELL executed',
    book_label: 'Bot (Paper)',
    is_win: i % 2 === 1,
    stop_loss: 1185.15,
    take_profit: 1333.3,
    entry_confidence: 0.68,
    last_confidence: 0.61,
    strategy_name: 'ML swing (large)',
    cap_tier: 'large',
    price_5d_after_exit: null,
    return_5d_after_exit: null,
    price_15d_after_exit: null,
    return_15d_after_exit: null,
  }))
}

/** The Records page's period card (the PaperReport shape in src/trademind/paperReport.ts). */
function bigPaperReport(n: number) {
  const totals = { trades: n, wins: Math.floor(n / 2), gross_inr: '1234567890.00', charges_inr: '18518518.35', net_inr: '1216049371.65', net_differs_from_stored: 0 }
  return {
    period: 'month',
    periods: Array.from({ length: 12 }, (_, m) => ({
      ...totals,
      trades: 12,
      key: `2026-${String(m + 1).padStart(2, '0')}`,
      label: new Date(Date.UTC(2026, m, 1)).toLocaleString('en-IN', { month: 'long', year: 'numeric', timeZone: 'UTC' }),
      first_day: `2026-${String(m + 1).padStart(2, '0')}-01`,
      last_day: `2026-${String(m + 1).padStart(2, '0')}-28`,
    })),
    totals,
    rows: Array.from({ length: n }, (_, i) => ({
      trade_id: 7000 + i,
      exit_date: day(i + 9),
      symbol: bigSymbol(i),
      security_id: 500 + i,
      strategy: 'ML swing (large)',
      horizon_days: 15,
      shares: 98_765,
      gross_inr: '9753000.00',
      charges_inr: '123456.00',
      net_inr: '9629544.00',
      exit_reason: 'target',
      rule_version: 'v1',
    })),
    rows_total: n,
    rows_truncated: false,
    financial_year_note: 'Indian financial years run 1 April to 31 March.',
    definitions: { net: 'After costs: before costs minus costs.' },
  }
}

const bigSummary = {
  ...portfolioSummary,
  starting_capital: 12_34_56_789,
  total_value: 12_98_76_543,
  cash: 3_45_67_890,
  holdings_value: 9_53_08_653,
  realized_pnl: 54_32_100,
  unrealized_pnl: 10_87_654,
  total_pnl: 64_19_754,
  open_positions: 40,
  total_trades: 60,
}

/** The bot book: big summary, 40 open positions, 60 finished trades. Bot positions lists the run's holding
 *  decisions, so the run gets one HOLD/MONITOR decision per open position too. */
async function bigBook(page: Page, trades = 60) {
  const holding = brainLatestRun.decisions.find((d) => d.kind === 'holding')!
  const holdings = Array.from({ length: 40 }, (_, i) => ({ ...holding, id: 9500 + i, symbol: bigSymbol(i), word: i % 2 ? 'MONITOR' : 'HOLD' }))
  const ideas = brainLatestRun.decisions.filter((d) => d.kind !== 'holding')
  await page.route('**/api/v1/brain/runs/latest**', (r) => json(r, { ...brainLatestRun, decisions: [...ideas, ...holdings] }))
  await at(page, '/portfolio/summary', () => bigSummary)
  await at(page, '/portfolio/positions/detailed', (u) => (u.searchParams.get('book') === 'bot' || u.searchParams.get('book') === 'all' ? bigPositions(40) : []))
  await at(page, '/portfolio/trades', () => bigTrades(trades))
}

/** The stock page's run holds an idea for the long-named stock, with long reasons and a long score trail. */
async function bigStock(page: Page) {
  const base = brainLatestRun.decisions[0]!
  const idea = {
    ...base,
    id: 9901,
    symbol: STOCK,
    reasons: Array.from({ length: 6 }, (_, i) => `Fictional reason ${i + 1}: the price closed above the high of the last month on rising volume, with the sector also rising.`),
    evidence_text: 'Price closed above the high of the last month, and stayed there for three sessions in a row.',
  }
  await page.route('**/api/v1/brain/runs/latest**', (r) => json(r, { ...brainLatestRun, decisions: [idea, ...brainLatestRun.decisions] }))
  await at(page, `/ml/score-trail/${STOCK}`, () => ({
    symbol: STOCK,
    score_trail: Array.from({ length: 120 }, (_, i) => ({ date: day(i), score: 0.5 + ((i % 20) - 10) / 100, band: 'strong', model_version: '12' })),
    score_band: 'strong',
    last_score: 0.6,
  }))
}

const PAGES: { name: string; path: string; setup: (page: Page) => Promise<void>; list: boolean; onScreen: string }[] = [
  { name: 'Stock page', path: `/trademind/stock/${STOCK}`, setup: bigStock, list: false, onScreen: STOCK },
  { name: 'Stock analysis', path: `/trademind/stock/${STOCK}/analysis`, setup: bigStock, list: false, onScreen: STOCK },
  { name: 'Portfolio', path: '/trademind/portfolio', setup: (p) => bigBook(p), list: true, onScreen: bigSymbol(0) },
  { name: 'Bot positions', path: '/trademind/positions', setup: (p) => bigBook(p), list: true, onScreen: bigSymbol(0) },
  {
    name: 'Records',
    path: '/trademind/records',
    setup: async (p) => {
      await bigBook(p, 150)
      await at(p, '/portfolio/paper-report', () => bigPaperReport(150))
    },
    list: true,
    onScreen: bigSymbol(0),
  },
]

test.describe('phone width with full-size data, member, new look', () => {
  test.use(PHONE_USE)
  for (const { name, path, setup, list, onScreen } of PAGES) {
    test(`${name} fits 390 px with full-size data`, async ({ page }) => {
      await mockApi(page, { role: 'member' })
      await setup(page)
      await openNewLook(page, path)
      await expect(page).toHaveURL(new RegExp(`${path}$`))
      // The longest-case symbol itself is on screen (exact text: a shorter symbol must not satisfy this).
      await expect(page.getByText(onScreen, { exact: true }).first()).toBeVisible()
      if (list) expect(await page.evaluate(() => document.documentElement.scrollHeight), `${name} shows more than one screen`).toBeGreaterThan(PHONE.height)
      await expectFits(page, `${name} (full-size)`)
    })
  }
})
