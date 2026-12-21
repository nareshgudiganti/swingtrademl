// Release flow 5 (docs/ai/ops RC acceptance pack): "How my saved ideas turned out" on My Watchlist, in a real browser,
// on the New look (the only look users get). The page shows what the server recorded (GET /me/watchlist/outcomes)
// and never works an outcome out itself. The grading, "only the caller's own list" and "no account figures" rules are
// the server's and are tested in backend/tests/test_saved_idea_outcomes_api.py; here we check what each person sees:
// every outcome in plain words, "so far" only on a running idea with a return, nothing guessed when a figure is
// missing, the counts line, removed and renamed ideas, and the table at phone and desktop width. Fake backend only.
import type { Page } from '@playwright/test'

import type { SavedIdeaEvidence, SavedIdeaOutcome, SavedIdeaOutcomeKind, SavedIdeaOutcomes } from '../src/api/types'
import { mockApi, type Role } from './support/mockApi'
import { expect, openPage, test } from './support/test'

const json = (body: unknown, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) })

const NOTE = "This shows what was recorded after each idea was saved, by the app's own plan rule. It does not say why it turned out that way."
const RULE = { stop_pct: -4, target_pct: 8, horizon_days: 15, source: "the Groww tracker's plan rule, read on stored daily closes" }

const NOTHING: SavedIdeaEvidence = { found: false, reason: 'Nothing was recommended.', brain: null, signal: null }
const BRAIN: SavedIdeaEvidence = {
  found: true,
  reason: null,
  brain: {
    decision_id: 501,
    run_id: 'run-2026-09-30',
    published_at: '2026-09-30T18:05:00+05:30',
    word: 'TRADE',
    score: 0.71,
    plan: { entry_low: 2000, entry_high: 2010, target: 2160, stop: 1920, horizon_days: 15 },
    reasons: ['Strong sector'],
    research_experiment: false,
  },
  signal: null,
}
const EXPERIMENT: SavedIdeaEvidence = {
  ...BRAIN,
  brain: { ...BRAIN.brain!, decision_id: 502, word: 'WATCH', score: 0.55, research_experiment: true, plan: { ...BRAIN.brain!.plan, target: 540, stop: 480 } },
}
const SIGNAL: SavedIdeaEvidence = {
  found: true,
  reason: null,
  brain: null,
  signal: { signal_id: 77, published_at: '2026-10-01T16:00:00+05:30', type: 'BUY', score: 0.6, plan: { price: 300, target: 324, stop: 288, horizon_days: 15 } },
}

function row(symbol: string, outcome: SavedIdeaOutcomeKind, o: Partial<SavedIdeaOutcome> = {}): SavedIdeaOutcome {
  const finished = outcome === 'target_hit' || outcome === 'stop_hit' || outcome === 'time_expired'
  return {
    symbol,
    security_id: 7000 + symbol.length,
    name: `${symbol} (fictional test name)`,
    saved_on: '2026-09-30',
    removed_on: null,
    source: 'manual',
    outcome,
    label: outcome,
    resolved_on: finished ? '2026-10-08' : null,
    day_number: finished ? 6 : null,
    return_pct: null,
    entry_price: 2005,
    entry_source: 'added_close',
    missing_days: null,
    detail: null,
    evidence_at_save: NOTHING,
    ...o,
  }
}

function answer(items: SavedIdeaOutcome[]): SavedIdeaOutcomes {
  const counts = { target_hit: 0, stop_hit: 0, time_expired: 0, incomplete: 0, pending: 0 }
  for (const r of items) counts[r.outcome] += 1
  return { as_of: '2026-10-16', grading_rule: RULE, counts, items, note: NOTE }
}

/** The owner's list: every outcome, a removed idea, a renamed stock (graded under its new symbol). */
const OWNER_ROWS = [
  row('RC5HIT', 'target_hit', { return_pct: 8.4, evidence_at_save: BRAIN }),
  row('RC5STOP', 'stop_hit', { day_number: 3, resolved_on: '2026-10-05', return_pct: -4.6, evidence_at_save: SIGNAL }),
  row('RC5TIME', 'time_expired', { day_number: 15, resolved_on: '2026-10-21', return_pct: 1.2 }),
  row('RC5GONE', 'time_expired', { day_number: 15, resolved_on: '2026-10-21', return_pct: -0.8, removed_on: '2026-10-10' }),
  row('RC5GAP', 'incomplete', { missing_days: 2, detail: '2 price day(s) inside the 15 days are missing, so the outcome cannot be told.' }),
  row('RC5RUN', 'pending', { saved_on: '2026-10-12', return_pct: 2.3, evidence_at_save: EXPERIMENT }),
  row('RC5NEW', 'pending', { saved_on: '2026-10-16', return_pct: null }),
  row('RC5RENAMED', 'target_hit', { name: 'Renamed Co (fictional, symbol changed after it was saved)', return_pct: 9.1 }),
]
const MEMBER_ROWS = [
  row('MEMHIT', 'target_hit', { return_pct: 8.2, evidence_at_save: BRAIN }),
  row('MEMSTOP', 'stop_hit', { return_pct: -4.1 }),
  row('MEMRUN', 'pending', { return_pct: -1.5 }),
]

async function setup(page: Page, role: Role, outcomes: SavedIdeaOutcomes | 'missing') {
  await mockApi(page, { role })
  const asked: string[] = []
  await page.route(
    (u) => u.pathname === '/api/v1/me/watchlist',
    (r) => r.fulfill(json({ items: [], limit: 50 })),
  )
  await page.route(
    (u) => u.pathname === '/api/v1/me/watchlist/outcomes',
    (r) => {
      const u = new URL(r.request().url())
      asked.push(`${r.request().method()} ${u.pathname}${u.search}`)
      return outcomes === 'missing' ? r.fulfill(json({ detail: 'Not Found' }, 404)) : r.fulfill(json(outcomes))
    },
  )
  return asked
}

const card = (page: Page) => page.getByTestId('saved-ideas')
const rowFor = (page: Page, symbol: string) =>
  card(page).getByTestId('saved-idea-row').filter({ has: page.getByText(symbol, { exact: true }) })

async function openList(page: Page) {
  await openPage(page, '/trademind/watchlist')
  await expect(card(page).getByRole('heading', { name: 'How my saved ideas turned out' })).toBeVisible()
}

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
})

test.describe('flow 5: saved-idea outcomes', () => {
  test('owner: every recorded outcome in plain words, nothing guessed, counts line matches the rows', async ({ page }) => {
    const asked = await setup(page, 'owner', answer(OWNER_ROWS))
    await openList(page)

    await expect(card(page).getByTestId('saved-idea-row')).toHaveCount(OWNER_ROWS.length)
    await expect(card(page).getByTestId('saved-idea-label')).toContainText('They are not validated predictions.')

    const hit = rowFor(page, 'RC5HIT')
    await expect(hit).toContainText('Target hit')
    await expect(hit).toContainText('day 6, 8 Oct 2026')
    await expect(hit).toContainText('+8.4%')
    await expect(hit.getByTestId('saved-idea-evidence')).toHaveText(
      'Brain idea (TRADE, score 71) published 30 Sept 2026; its plan: target ₹2160, stop ₹1920, 15 days',
    )

    const stop = rowFor(page, 'RC5STOP')
    await expect(stop).toContainText('Stop hit')
    await expect(stop).toContainText('day 3, 5 Oct 2026')
    await expect(stop).toContainText('−4.6%')
    await expect(stop.getByTestId('saved-idea-evidence')).toHaveText('BUY signal published 1 Oct 2026; its plan: target ₹324, stop ₹288')

    const time = rowFor(page, 'RC5TIME')
    await expect(time).toContainText('Time ran out')
    await expect(time).toContainText('day 15, 21 Oct 2026')
    await expect(time.getByTestId('saved-idea-evidence')).toHaveText('Nothing was recommended.')

    // Missing price days: says so, shows no return and no finishing day.
    const gap = rowFor(page, 'RC5GAP')
    await expect(gap).toContainText('Incomplete data')
    await expect(gap).toContainText('2 price day(s) inside the 15 days are missing, so the outcome cannot be told.')
    await expect(gap.locator('td[data-label="Return"]')).toHaveText('—')
    await expect(gap).not.toContainText(/day \d+,/)

    // Still running: the return so far is labelled "so far"; with no return yet, a dash and no "so far".
    const run = rowFor(page, 'RC5RUN')
    await expect(run).toContainText('Not finished yet')
    await expect(run.locator('td[data-label="Return"]')).toHaveText('+2.3%so far')
    await expect(run).not.toContainText(/day \d+,/)
    await expect(run.getByTestId('saved-idea-evidence')).toContainText('Brain idea (a research experiment, not a recommendation, score 55)')
    const fresh = rowFor(page, 'RC5NEW')
    await expect(fresh.locator('td[data-label="Return"]')).toHaveText('—')

    // Counts line: the five outcomes, in order, matching the rows on the page.
    const shown = await card(page).getByTestId('saved-idea-row').evaluateAll((rows) => rows.map((r) => r.getAttribute('data-outcome')))
    const n = (k: string) => shown.filter((o) => o === k).length
    await expect(card(page).getByTestId('saved-idea-counts')).toHaveText(
      `Target hit: ${n('target_hit')} · Stop hit: ${n('stop_hit')} · Time ran out: ${n('time_expired')} · Incomplete data: ${n('incomplete')} · Not finished yet: ${n('pending')}`,
    )
    await expect(card(page).getByTestId('saved-idea-counts')).toHaveText(
      'Target hit: 2 · Stop hit: 1 · Time ran out: 2 · Incomplete data: 1 · Not finished yet: 2',
    )

    // The rule comes from the server's grading rule, the note is the server's own.
    await expect(card(page).getByTestId('saved-idea-rule')).toHaveText(
      `Read by the app’s plan on the stored closing prices: a 4% fall is a stop, a +8% rise is a target, and day 15 is when time runs out. ${NOTE}`,
    )
    // Display only: one read, no writes, no person named in the request.
    expect(asked).toEqual(['GET /api/v1/me/watchlist/outcomes'])
  })

  test('owner: a removed idea is still graded and says when it was removed; a renamed stock shows under its new symbol', async ({ page }) => {
    await setup(page, 'owner', answer(OWNER_ROWS))
    await openList(page)
    const gone = rowFor(page, 'RC5GONE')
    await expect(gone).toContainText('removed 10 Oct 2026')
    await expect(gone).toContainText('Time ran out')
    await expect(gone).toContainText('−0.8%')
    const renamed = rowFor(page, 'RC5RENAMED')
    await expect(renamed).toContainText('Renamed Co (fictional, symbol changed after it was saved)')
    await expect(renamed).toContainText('Target hit')
    await expect(renamed).toContainText('+9.1%')
  })

  test('member: sees only the rows the server returns for them, with the public Brain verdict', async ({ page }) => {
    const asked = await setup(page, 'member', answer(MEMBER_ROWS))
    await openList(page)
    await expect(card(page).getByTestId('saved-idea-row')).toHaveCount(3)
    for (const s of ['MEMHIT', 'MEMSTOP', 'MEMRUN']) await expect(rowFor(page, s)).toHaveCount(1)
    await expect(card(page)).not.toContainText('RC5')
    await expect(rowFor(page, 'MEMHIT').getByTestId('saved-idea-evidence')).toContainText('Brain idea (TRADE, score 71)')
    await expect(rowFor(page, 'MEMRUN').locator('td[data-label="Return"]')).toHaveText('−1.5%so far')
    await expect(card(page).getByTestId('saved-idea-counts')).toHaveText(
      'Target hit: 1 · Stop hit: 1 · Time ran out: 0 · Incomplete data: 0 · Not finished yet: 1',
    )
    expect(asked).toEqual(['GET /api/v1/me/watchlist/outcomes'])
  })

  test('member with nothing saved: a plain empty line and zero counts', async ({ page }) => {
    await setup(page, 'member', answer([]))
    await openList(page)
    await expect(card(page).locator('[data-state="empty"]')).toHaveText('You have not saved any ideas yet.')
    await expect(card(page).getByTestId('saved-idea-table')).toHaveCount(0)
    await expect(card(page).getByTestId('saved-idea-counts')).toHaveText(
      'Target hit: 0 · Stop hit: 0 · Time ran out: 0 · Incomplete data: 0 · Not finished yet: 0',
    )
  })

  test('a server without the outcomes read shows no card, and My Watchlist still works', async ({ page }) => {
    await setup(page, 'member', 'missing')
    await openPage(page, '/trademind/watchlist')
    await expect(page.getByRole('heading', { level: 1, name: 'My Watchlist' })).toBeVisible()
    await expect(page.getByText('This list is yours only.')).toBeVisible()
    await expect(card(page)).toHaveCount(0)
  })

  test('at 1280 px the table fits without sideways scrolling', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 })
    await setup(page, 'owner', answer(OWNER_ROWS))
    await openList(page)
    const box = card(page).locator('.tmn-saved-box')
    await expect(card(page).locator('thead')).toBeVisible()
    const fits = await box.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)
    expect(fits).toBe(true)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  })

  test('at 375 px each row is a stacked card with its column names, and the page does not scroll sideways', async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 800 })
    await setup(page, 'owner', answer(OWNER_ROWS))
    await openList(page)
    const first = rowFor(page, 'RC5HIT')
    await expect(first).toHaveCSS('display', 'block')
    // Column names are drawn before each value (the table header is hidden from sight).
    const label = await first
      .locator('td[data-label="What was recorded"]')
      .evaluate((td) => getComputedStyle(td, '::before').content)
    expect(label).toBe('"What was recorded"')
    expect(await card(page).locator('thead').evaluate((t) => t.getBoundingClientRect().width)).toBeLessThanOrEqual(1)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  })
})
