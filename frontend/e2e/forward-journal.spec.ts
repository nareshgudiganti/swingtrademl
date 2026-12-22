// Release flow 8 (docs/ai/ops RC acceptance pack): the Forward Journal (Paper Observatory > Journal, owner only), in a
// real browser on the New look (the only look users get). Pick a day and read Bought / Sold / Held back / Picks /
// Portfolio values / Checks; read one open and one finished multi-day position day by day (price mark, the model's
// score with its own model name and version, the Brain's score, evidence, the Brain's day). A missing part says
// "Not available"; held-back ideas are not positions; the review box is the only write, and only when saved.
// Simulated paper portfolios only, fake backend only: nothing here trades.
import type { Page } from '@playwright/test'

import type { ForwardDay, ForwardDays, ForwardReview, ForwardRuns } from '../src/trademind/paperForward'
import type { PositionDay, PositionHistory, PositionList } from '../src/trademind/paperForwardPositions'
import { mockApi, type Role } from './support/mockApi'
import { expect, openPage, test } from './support/test'

const json = (body: unknown, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) })
const RUN = 'fwd-2026-12-01'
const BASE = `/api/v1/paper/observatory/forward/${RUN}`

const RUNS: ForwardRuns = { runs: [{ run_key: RUN, active: true, model: 'e2e-model v1', start_session: '2026-12-01', planned_sessions: 20 }] }

const DAYS: ForwardDays = {
  days: [
    { date: '2026-12-03', status: 'complete', failed_checks: 0, review_status: 'not_reviewed', inputs_complete: true },
    { date: '2026-12-02', status: 'late', failed_checks: 1, review_status: 'reviewed', inputs_complete: true },
    { date: '2026-12-01', status: 'complete', failed_checks: 0, review_status: 'issue', inputs_complete: false },
  ],
}

const NO_REVIEW: ForwardReview = { status: 'not_reviewed', comment: '', issue_ref: '' }
const portfolio = { id: 1, persona_key: 'p1-1L', policy: 'model_only', balance_inr: 100000, counts_in_comparison: true, open_trades: 1, completed_trades: 1, total_return: 0.0123 }

const DAY_3: ForwardDay = {
  date: '2026-12-03',
  status: 'complete',
  reason: '',
  market_mode: 'NORMAL',
  mode_source: 'brain',
  data: { inputs_complete: true },
  decisions: [
    { scope: 'model_only', symbol: 'INFY', score: 0.7123, block_reason: null, provenance: 'score_ledger' },
    { scope: 'brain_filtered', symbol: 'ITC', score: 0.6551, block_reason: 'sector_cap: IT 25%', provenance: 'score_ledger' },
  ],
  opened: [{ portfolio: 'p1-1L', policy: 'model_only', symbol: 'INFY', qty: 10, price: 1500, cost: 15018.4 }],
  closed: [{ portfolio: 'p1-1L', policy: 'model_only', symbol: 'TCS', reason: 'target', qty: 5, price: 4104, proceeds: 20495.6 }],
  held_back: [{ portfolio: 'p5-5L', policy: 'brain_filtered', symbol: 'ITC', reason: 'held_back: sector_cap: IT 25%' }],
  portfolios: [{ ...portfolio, cash: 50000, equity: 101234.4, day_return: 0.0123 }],
  checks: [{ name: 'accounting', component: 'ledger', expected: 'value = cash + holdings', actual: 'matches', passed: true }],
  review: NO_REVIEW,
}

/** A day rebuilt afterwards: nothing happened, one check failed. */
const DAY_2: ForwardDay = {
  ...DAY_3,
  date: '2026-12-02',
  status: 'late',
  reason: 'The job ran the next morning',
  decisions: [],
  opened: [],
  closed: [],
  held_back: [],
  portfolios: [],
  checks: [{ name: 'prices_fresh', component: 'prices', expected: 'a new close', actual: 'same as the day before', passed: false }],
  review: { status: 'reviewed', comment: 'Late but fine.', issue_ref: '' },
}

const POSITIONS: PositionList = {
  positions: [
    { portfolio: 'p1-1L', policy: 'model_only', security_id: 101, symbol: 'INFY', opened_on: '2026-12-03', closed_on: null, state: 'open' },
    { portfolio: 'p1-1L', policy: 'model_only', security_id: 102, symbol: 'TCS', opened_on: '2026-12-01', closed_on: '2026-12-03', state: 'finished' },
  ],
}

const model = (score: number, o: Partial<NonNullable<PositionDay['model']>> = {}) =>
  ({ score, source: 'score_ledger' as const, name: 'e2e-model', version: 'v1', ...o })
const brain = (score: number, word: string, stale = false) =>
  ({ score, word, state: 'assessed', model: { id: 3, name: 'brain-score', version: 'v3' }, stale })
const EVIDENCE = { status: 'unvalidated', registry_role: 'final', research_config_sha256: null, from: 'horizon_record' as const }

const INFY: PositionHistory = {
  ...POSITIONS.positions[0]!,
  horizon_days: 15,
  run_model: { name: 'e2e-model', version: 'v1' },
  profile_read: true,
  note: 'Every number is stored.',
  days: [
    {
      date: '2026-12-03', events: ['bought'], mark: { qty: 10, mark: 1500, value: 15000, half_done: false, stale: false },
      model: model(0.7123), brain: brain(0.6551, 'TRADE'), evidence: EVIDENCE, inputs_complete: true,
      brain_day: { banner: 'NORMAL', approved_this_stock: true },
    },
    // Nothing stored for this day: every part says so.
    { date: '2026-12-04', events: [], mark: null, model: null, brain: null, evidence: null, inputs_complete: false, brain_day: null },
  ],
}

const TCS: PositionHistory = {
  ...POSITIONS.positions[1]!,
  horizon_days: 15,
  run_model: { name: 'e2e-model', version: 'v1' },
  profile_read: true,
  note: 'Every number is stored.',
  days: [
    {
      date: '2026-12-01', events: ['bought'], mark: { qty: 10, mark: 3800, value: 38000, half_done: false, stale: false },
      model: model(0.64, { source: 'pick_record' }), brain: brain(0.61, 'TRADE'), evidence: EVIDENCE, inputs_complete: true,
      brain_day: { banner: 'NORMAL', approved_this_stock: false },
    },
    {
      date: '2026-12-02', events: ['sold half'], mark: { qty: 5, mark: 3990, value: 19950, half_done: true, stale: true },
      model: model(0.66, { name: null, version: null }), brain: brain(0.6, 'WATCH', true), evidence: { ...EVIDENCE, status: 'insufficient', registry_role: null },
      inputs_complete: true, brain_day: { banner: 'DEFENSIVE', approved_this_stock: false },
    },
    {
      date: '2026-12-03', events: ['sold the rest'], mark: { qty: 5, mark: 4104, value: 20520, half_done: true, stale: false },
      model: model(0.69, { name: null, version: null, name_from: 'run' }), brain: brain(0.58, 'WATCH'), evidence: EVIDENCE,
      inputs_complete: true, brain_day: { banner: 'NORMAL', approved_this_stock: false },
    },
  ],
}

type Opts = { saveFails?: boolean }

/** The forward-observation reads, plus a log of every write the page sends to the paper routes. */
async function setup(page: Page, role: Role = 'owner', o: Opts = {}) {
  await mockApi(page, { role })
  const seen = { reads: [] as string[], writes: [] as { method: string; path: string; body: unknown }[] }
  await page.route(
    (u) => u.pathname.startsWith('/api/v1/paper/'),
    (r) => {
      const req = r.request()
      const u = new URL(req.url())
      const path = u.pathname
      if (req.method() !== 'GET') {
        seen.writes.push({ method: req.method(), path, body: req.postDataJSON() })
        return o.saveFails ? r.fulfill(json({ detail: 'boom' }, 500)) : r.fulfill(json(req.postDataJSON()))
      }
      seen.reads.push(`${path}${u.search}`)
      if (path === '/api/v1/paper/observatory/forward') return r.fulfill(json(RUNS))
      if (path === '/api/v1/paper/observatory/runs') return r.fulfill(json({ runs: [] }))
      if (path === `${BASE}/days`) return r.fulfill(json(DAYS))
      if (path === `${BASE}/days/2026-12-03`) return r.fulfill(json(DAY_3))
      if (path === `${BASE}/days/2026-12-02`) return r.fulfill(json(DAY_2))
      if (path === `${BASE}/positions`) return r.fulfill(json(POSITIONS))
      if (path === `${BASE}/positions/p1-1L/101`) return r.fulfill(json(INFY))
      if (path === `${BASE}/positions/p1-1L/102`) return r.fulfill(json(TCS))
      return r.fulfill(json({ detail: 'Not Found' }, 404))
    },
  )
  return seen
}

async function openJournal(page: Page) {
  await openPage(page, '/trademind/paper-observatory')
  await expect(page.getByTestId('paper-obs-page')).toBeVisible()
  await page.getByRole('tab', { name: 'Journal' }).click()
  await expect(page.getByTestId('paper-journal-day')).toBeVisible()
}

const tableAfter = (page: Page, heading: string) => page.locator(`h4:text-is("${heading}") + *`)
const rowsOf = (page: Page, testid: string) => page.getByTestId(testid).locator('tbody tr')

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
})

test.describe('flow 8: Forward Journal', () => {
  test('owner: a day shows Bought, Sold, Held back, Picks, Portfolio values and Checks in plain words', async ({ page }) => {
    const seen = await setup(page)
    await openJournal(page)

    // The day list: status, missing inputs, review state and failed checks, newest first. The select is drawn before the
    // days arrive, so wait for the options instead of reading them once (that read was empty in CI).
    await expect(page.getByTestId('paper-journal-day').locator('option')).toHaveText([
      '2026-12-03 · Done on the day · Not reviewed',
      '2026-12-02 · Done late (rebuilt afterwards) · Reviewed · 1 failed check(s)',
      '2026-12-01 · Done on the day · inputs missing · Issue identified',
    ])

    await expect(page.getByText('2026-12-03: Done on the day')).toBeVisible()
    await expect(page.getByText('Genuine, made on the day, all inputs there · No problem recorded · market mode NORMAL')).toBeVisible()
    for (const h of ['Bought', 'Sold', 'Held back', 'Picks made at this day’s close', 'Portfolio values', 'Checks']) {
      await expect(page.locator('h4').filter({ hasText: h.replace('’', "'") }).first()).toBeVisible()
    }
    await expect(tableAfter(page, 'Bought')).toContainText('p1-1LINFY10₹1,500₹15,018')
    await expect(tableAfter(page, 'Sold')).toContainText('p1-1LTCSTarget reached5₹4,104₹20,496')
    await expect(tableAfter(page, 'Held back')).toContainText('p5-5LITCToo much already in this industry (IT 25%)')
    const picks = rowsOf(page, 'paper-journal-decisions')
    await expect(picks).toHaveCount(2)
    await expect(picks.nth(0)).toHaveText('Model onlyINFY0.712—')
    await expect(picks.nth(1)).toHaveText('Brain (brain_filtered)ITC0.655Too much already in this industry (IT 25%)')
    await expect(tableAfter(page, 'Portfolio values')).toContainText('p1-1L₹1,01,234₹50,0001.23%')
    await expect(tableAfter(page, 'Checks')).toContainText('The money adds upPassedvalue = cash + holdingsmatches')

    expect(seen.writes, 'reading the journal must not write').toEqual([])
  })

  test('owner: picking another day shows that day, with plain empty lines and its failed check', async ({ page }) => {
    const seen = await setup(page)
    await openJournal(page)
    await page.getByTestId('paper-journal-day').selectOption('2026-12-02')

    await expect(page.getByText('2026-12-02: Done late (rebuilt afterwards)')).toBeVisible()
    await expect(page.getByText(/Rebuilt afterwards: never counted as genuine evidence · The job ran the next morning/)).toBeVisible()
    for (const empty of ['Nothing was bought.', 'Nothing was sold.', 'Nothing was held back.', 'No picks.', 'No values: the day did not finish.']) {
      await expect(page.getByText(empty, { exact: true })).toBeVisible()
    }
    await expect(tableAfter(page, 'Checks')).toContainText('Prices are new, not copiedFaileda new closesame as the day before')
    // The review box shows that day's stored review.
    await expect(page.getByTestId('paper-review-status')).toHaveValue('reviewed')
    await expect(page.getByLabel('Comment')).toHaveValue('Late but fine.')
    expect(seen.reads).toContain(`${BASE}/days/2026-12-02`)
    expect(seen.writes).toEqual([])
  })

  test('owner: an open position, day by day, with its own model name; a day with nothing stored says "Not available"', async ({ page }) => {
    await setup(page)
    await openJournal(page)

    // Held-back ideas are not positions: ITC (held back) is not in the list.
    const pick = page.getByTestId('paper-position-pick')
    const options = (await pick.locator('option').allTextContents()).map((t) => t.replace(/\s+/g, ' ').trim())
    expect(options).toEqual(['INFY · p1-1L · 2026-12-03 to now', 'TCS · p1-1L · 2026-12-01 to 2026-12-03'])
    expect(options.join(' ')).not.toContain('ITC')

    await expect(page.getByText('INFY in p1-1L')).toBeVisible()
    await expect(page.getByText('Still held · bought 2026-12-03 · run model e2e-model v1')).toBeVisible()
    const days = rowsOf(page, 'paper-position-days')
    await expect(days).toHaveCount(2)
    await expect(days.nth(0)).toHaveText(
      '2026-12-03bought₹1,500 × 100.712 · e2e-model v10.655 · TRADE · brain-score v3Not validated · model role finalNORMAL · approved this stock',
    )
    await expect(days.nth(1)).toHaveText(
      '2026-12-04—Not availableNot availableNot availableNot available · some inputs were missing that day—',
    )
    await expect(page.getByText(/Scores are different questions and are never merged/)).toBeVisible()
  })

  test('owner: a finished multi-day position shows half sold, old prices, older Brain assessments and where each model name came from', async ({ page }) => {
    const seen = await setup(page)
    await openJournal(page)
    await page.getByTestId('paper-position-pick').selectOption({ label: 'TCS · p1-1L · 2026-12-01 to 2026-12-03' })

    await expect(page.getByText('TCS in p1-1L')).toBeVisible()
    await expect(page.getByText('Sold 2026-12-03 · bought 2026-12-01 · run model e2e-model v1')).toBeVisible()
    const days = rowsOf(page, 'paper-position-days')
    await expect(days).toHaveCount(3)
    await expect(days.nth(0)).toContainText('0.640 · e2e-model v1 (stored with the pick)')
    await expect(days.nth(1)).toHaveText(
      '2026-12-02sold half₹3,990 × 5 (half sold) (old price)0.660 · model not recorded0.600 · WATCH · brain-score v3 (older assessment)Not enough evidenceDEFENSIVE',
    )
    await expect(days.nth(2)).toContainText('0.690 · model not recorded (the run’s model)')
    await expect(days.nth(2)).toContainText('sold the rest')
    expect(seen.reads).toContain(`${BASE}/positions/p1-1L/102?opened_on=2026-12-01`)
    expect(seen.writes).toEqual([])
  })

  test('owner: the review box is the only write, sent only when saved, with exactly what was typed', async ({ page }) => {
    const seen = await setup(page)
    await openJournal(page)

    await page.getByTestId('paper-review-status').selectOption('issue')
    await page.getByLabel('Issue link or number').fill('#999')
    await page.getByLabel('Comment').fill('Checked the fills.')
    expect(seen.writes, 'nothing is sent while typing').toEqual([])

    await page.getByTestId('paper-review-save').click()
    await expect(page.getByText('Saved.')).toBeVisible()
    expect(seen.writes).toEqual([
      { method: 'PUT', path: `${BASE}/days/2026-12-03/review`, body: { status: 'issue', comment: 'Checked the fills.', issue_ref: '#999' } },
    ])
  })

  test('owner: a review that cannot be saved says so in plain words and keeps what was typed', async ({ page }) => {
    await setup(page, 'owner', { saveFails: true })
    await openJournal(page)
    await page.getByLabel('Comment').fill('Try this.')
    await page.getByTestId('paper-review-save').click()
    await expect(page.getByText('Could not save. Try again.')).toBeVisible()
    await expect(page.getByText('Saved.')).toHaveCount(0)
    await expect(page.getByLabel('Comment')).toHaveValue('Try this.')
    await expect(page.getByTestId('paper-review-save')).toBeEnabled()
  })

  test('at 375 px the page does not scroll sideways; wide tables scroll inside their cards', async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 800 })
    await setup(page)
    await openJournal(page)
    await expect(rowsOf(page, 'paper-position-days')).toHaveCount(2)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    const wrap = page.getByTestId('paper-position-days').locator('xpath=..')
    expect(await wrap.evaluate((el) => getComputedStyle(el).overflowX)).toMatch(/auto|scroll/)
  })

  test('member: the Paper Observatory is owner only; it goes to Today and reads nothing from it', async ({ page }) => {
    const seen = await setup(page, 'member')
    await openPage(page, '/trademind/paper-observatory')
    await expect(page).toHaveURL(/\/trademind$/)
    await expect(page.getByTestId('paper-obs-page')).toHaveCount(0)
    expect(seen.reads).toEqual([])
    expect(seen.writes).toEqual([])
  })
})
