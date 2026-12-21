// Release flow 7 (docs/ai/ops RC acceptance pack): "Similar past cases" on the Today and Discover idea tables, and
// "Save to my watchlist" (Today row, Discover row, stock page), in a real browser, on the New look (the only look
// users get). Similar cases are counts only, from one batched read per run
// (GET /brain/runs/{run_id}/similar-cases); saving uses POST /me/watchlist, which the fake list below answers the way
// the real one does (an existing stock comes back as saved, the 51st is refused with the server's own sentence).
// Fake backend only: nothing here trades.
import type { Page } from '@playwright/test'

import latestRun from './fixtures/brain-latest-run.json' with { type: 'json' }
import { mockApi, type Role } from './support/mockApi'
import { expect, openPage, test } from './support/test'

const RUN_ID = latestRun.run_id
const MAX_ITEMS = 50
const FULL = `Your list is full (${MAX_ITEMS} stocks). Remove one to add another.`
const json = (body: unknown, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) })

/** Same shape as SimilarCasesItem in src/trademind/beginner/api.ts (copied: that file pulls in the app's API client,
 *  which the e2e type check cannot load). */
type SimilarCasesItem = {
  horizon_days: number
  recorded: boolean
  status: 'enough_cases' | 'insufficient' | 'not_recorded'
  headline: string
  min_cases: number
  model: { name: string | null; version: string | null; note: string }
  historical: {
    similar_cases: number | null
    situation: string | null
    widened: string[]
    stock_graded_days: number
    stock_evidence_range: { from: string | null; to: string | null }
  }
  forward: { finished_records: number; ended: Record<string, number>; range: { from: string | null; to: string | null } }
}

/** INFY: enough cases to show, with history and our own finished records kept apart. */
const ENOUGH: SimilarCasesItem = {
  horizon_days: 5,
  recorded: true,
  status: 'enough_cases',
  headline: 'Enough similar past cases to show',
  min_cases: 20,
  model: { name: 'e2e-swing', version: 'v2', note: 'The model that scored this idea on the night' },
  historical: {
    similar_cases: 34,
    situation: 'Calm, rising market',
    widened: ['sector'],
    stock_graded_days: 120,
    stock_evidence_range: { from: '2025-01-02', to: '2026-10-09' },
  },
  forward: { finished_records: 3, ended: { target: 1, stop: 1, time: 1 }, range: { from: '2026-09-01', to: '2026-10-09' } },
}

/** HDFCBANK: some cases, but fewer than the minimum, so none are shown. */
const INSUFFICIENT: SimilarCasesItem = {
  ...ENOUGH,
  status: 'insufficient',
  headline: 'Insufficient evidence',
  historical: { ...ENOUGH.historical, similar_cases: 7, widened: [] },
  forward: { finished_records: 0, ended: {}, range: { from: null, to: null } },
}

/** ITC has no entry at all: "not recorded". */
const SIMILAR = { run_id: RUN_ID, horizon_days: 5, min_cases: 20, items: { INFY: ENOUGH, HDFCBANK: INSUFFICIENT } }

const PAGES = [
  { name: 'Today', path: '/trademind', table: 'top-ideas' },
  { name: 'Discover', path: '/trademind/opportunities', table: 'discover-table' },
] as const

async function setup(page: Page, role: Role) {
  await mockApi(page, { role })
}

/** Serves the run's similar cases (or a 500) and records every path asked for. */
async function serveSimilar(page: Page, answer: unknown | 'error' = SIMILAR) {
  const asked: string[] = []
  await page.route(
    (u) => u.pathname.startsWith('/api/v1/brain/runs/') && u.pathname.endsWith('/similar-cases'),
    (r) => {
      asked.push(new URL(r.request().url()).pathname)
      return answer === 'error' ? r.fulfill(json({ detail: 'boom' }, 500)) : r.fulfill(json(answer))
    },
  )
  return asked
}

type Failure = { status: number; detail?: string }

/** A watchlist that behaves like the real /me/watchlist: repeat-safe, full at 50. `failNext` refuses the next save once. */
async function fakeWatchlist(page: Page, start: string[] = []) {
  const item = (symbol: string) => ({
    symbol, name: null, added_at: '2026-10-16T19:00:00+05:30', removed_at: null, note: null,
  })
  const items = start.map(item)
  const posts: string[] = []
  let next: Failure | undefined
  await page.route(
    (u) => u.pathname === '/api/v1/me/watchlist',
    (r) => {
      const req = r.request()
      if (req.method() !== 'POST') return r.fulfill(json({ items, limit: MAX_ITEMS }))
      const { symbol } = req.postDataJSON() as { symbol: string }
      posts.push(symbol)
      if (next) {
        const f = next
        next = undefined
        return f.detail === undefined
          ? r.fulfill({ status: f.status, contentType: 'text/plain', body: 'Internal Server Error' })
          : r.fulfill(json({ detail: f.detail }, f.status))
      }
      const have = items.find((i) => i.symbol === symbol)
      if (have) return r.fulfill(json(have, 201)) // already on the list: nothing to do, one row stays
      if (items.length >= MAX_ITEMS) return r.fulfill(json({ detail: FULL }, 409))
      items.push(item(symbol))
      return r.fulfill(json(items[items.length - 1], 201))
    },
  )
  return { items, posts, failNext: (f: Failure) => void (next = f) }
}

const rowOf = (page: Page, table: string, symbol: string) =>
  page.getByTestId(table).locator('tbody tr').filter({ has: page.getByText(symbol, { exact: true }) })

test.beforeEach(async ({ page }) => {
  // The tables only exist on the New look; the e2e build defaults to Classic.
  await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
})

test.describe('flow 7: similar past cases on the idea tables', () => {
  for (const role of ['owner', 'member'] as const) {
    for (const p of PAGES) {
      test(`${role}, ${p.name}: three states, one read for the run, and the evidence opens with history and our records apart`, async ({ page }) => {
        await setup(page, role)
        const asked = await serveSimilar(page)
        await openPage(page, p.path)

        const infy = rowOf(page, p.table, 'INFY').getByTestId('similar-compact')
        await expect(infy).toContainText('Similar past cases: 34 (5-day)')
        await expect(rowOf(page, p.table, 'HDFCBANK').getByTestId('similar-compact')).toHaveText(
          'Similar past cases: not enough to show',
        )
        await expect(rowOf(page, p.table, 'ITC').getByTestId('similar-compact')).toHaveText('Similar past cases: not recorded')
        // Holdings are not ideas: no similar-cases line, no save button.
        await expect(page.getByTestId(p.table).getByTestId('similar-compact')).toHaveCount(3)

        // Closed until tapped: the evidence is one tap away.
        const history = infy.getByTestId('similar-cases-history')
        await expect(history).toBeHidden()
        await infy.locator('summary').click()
        await expect(history).toContainText('Market history: 34 similar past cases (matched loosely: sector left out)')
        await expect(history).toContainText('Situation: Calm, rising market')
        await expect(history).toContainText("This stock's graded 5-day past days: 120")
        const forward = infy.getByTestId('similar-cases-forward')
        await expect(forward).toContainText(
          'Our own finished live 5-day records for this stock (kept apart from the history above): 3 (1 reached the target, 1 hit the stop, 1 ran out of time)',
        )
        await expect(infy.getByTestId('similar-cases-model')).toHaveText(
          'Scored by e2e-swing v2, 5-day horizon. The model that scored this idea on the night.',
        )
        // Counts only: never a rate or a chance.
        await expect(infy).not.toContainText('%')
        await expect(infy).not.toContainText(/chance|proof|proven|validated/i)

        // One batched read for the whole run, not one per row.
        expect(new Set(asked)).toEqual(new Set([`/api/v1/brain/runs/${RUN_ID}/similar-cases`]))
      })
    }
  }

  test('member: when the similar-cases read fails, each idea says "not recorded" and the table still works', async ({ page }) => {
    await setup(page, 'member')
    await serveSimilar(page, 'error')
    await openPage(page, '/trademind')
    for (const s of ['INFY', 'HDFCBANK', 'ITC']) {
      await expect(rowOf(page, 'top-ideas', s).getByTestId('similar-compact')).toHaveText('Similar past cases: not recorded')
      await expect(rowOf(page, 'top-ideas', s).getByRole('button', { name: 'Save to my watchlist' })).toBeVisible()
    }
  })
})

test.describe('flow 7: save to my watchlist', () => {
  for (const role of ['owner', 'member'] as const) {
    test(`${role}: saves from a Today row, a Discover row and the stock page, and all three show on My Watchlist`, async ({ page }) => {
      await setup(page, role)
      await serveSimilar(page)
      const wl = await fakeWatchlist(page)

      await openPage(page, '/trademind')
      const today = rowOf(page, 'top-ideas', 'INFY').getByTestId('save-to-watchlist')
      await today.getByRole('button', { name: 'Save to my watchlist' }).click()
      await expect(today).toHaveText('INFY is on your watchlist.')
      await expect(today).toHaveAttribute('data-state', 'saved')

      await openPage(page, '/trademind/opportunities')
      const discover = rowOf(page, 'discover-table', 'HDFCBANK').getByTestId('save-to-watchlist')
      await discover.getByRole('button', { name: 'Save to my watchlist' }).click()
      await expect(discover).toHaveText('HDFCBANK is on your watchlist.')

      await openPage(page, '/trademind/stock/ITC')
      const stock = page.getByTestId('stock-save')
      await stock.getByRole('button', { name: 'Save to my watchlist' }).click()
      await expect(stock).toHaveText('ITC is on your watchlist.')

      expect(wl.posts).toEqual(['INFY', 'HDFCBANK', 'ITC'])
      await openPage(page, '/trademind/watchlist')
      const list = page.getByTestId('watch-table')
      for (const s of ['INFY', 'HDFCBANK', 'ITC']) await expect(list.getByRole('row').filter({ hasText: s })).toHaveCount(1)
    })
  }

  test('member: saving again after a reload says saved, and the list keeps one row', async ({ page }) => {
    await setup(page, 'member')
    const wl = await fakeWatchlist(page)
    await openPage(page, '/trademind/stock/INFY')
    const save = page.getByTestId('stock-save')
    await save.getByRole('button', { name: 'Save to my watchlist' }).click()
    await expect(save).toHaveText('INFY is on your watchlist.')

    await page.reload()
    await save.getByRole('button', { name: 'Save to my watchlist' }).click()
    await expect(save).toHaveText('INFY is on your watchlist.')
    await expect(save.getByRole('alert')).toHaveCount(0)

    expect(wl.posts).toEqual(['INFY', 'INFY'])
    await openPage(page, '/trademind/watchlist')
    await expect(page.getByTestId('watch-table').getByRole('row').filter({ hasText: 'INFY' })).toHaveCount(1)
  })

  const refusals: { name: string; fail: Failure; words: string }[] = [
    { name: '404 unknown stock', fail: { status: 404, detail: 'INFY is not a stock we know on the NSE.' }, words: 'We do not know INFY as an NSE stock, so it could not be saved.' },
    {
      name: "409 (the server's own sentence)",
      fail: { status: 409, detail: 'This company is already on your list as INFOSYS (its symbol changed to INFY).' },
      words: 'This company is already on your list as INFOSYS (its symbol changed to INFY).',
    },
    { name: '500 server error', fail: { status: 500 }, words: 'Could not save this stock just now. Please try again.' },
  ]
  for (const r of refusals) {
    test(`member: a ${r.name} shows plain words, keeps the button, and a second try can still save`, async ({ page }) => {
      await setup(page, 'member')
      const wl = await fakeWatchlist(page)
      wl.failNext(r.fail)
      await openPage(page, '/trademind/stock/INFY')
      const save = page.getByTestId('stock-save')
      const button = save.getByRole('button', { name: 'Save to my watchlist' })
      await button.click()

      await expect(save.getByRole('alert')).toHaveText(r.words)
      await expect(save.getByTestId('save-to-watchlist')).toHaveAttribute('data-state', 'error')
      await expect(button).toBeEnabled()
      await expect(save).not.toContainText('is on your watchlist')
      await expect(save).not.toContainText(/\b(404|409|500)\b|Internal Server Error/)
      expect(wl.items).toHaveLength(0)

      await button.click()
      await expect(save).toHaveText('INFY is on your watchlist.')
      expect(wl.items.map((i) => i.symbol)).toEqual(['INFY'])
    })
  }

  test('owner: a full list (50 stocks) refuses the 51st with the server’s sentence and nothing is added', async ({ page }) => {
    await setup(page, 'owner')
    const wl = await fakeWatchlist(page, Array.from({ length: MAX_ITEMS }, (_, i) => `FICT${i + 1}`))
    await openPage(page, '/trademind')
    const save = rowOf(page, 'top-ideas', 'INFY').getByTestId('save-to-watchlist')
    await save.getByRole('button', { name: 'Save to my watchlist' }).click()

    await expect(save.getByRole('alert')).toHaveText(FULL)
    await expect(save.getByRole('button', { name: 'Save to my watchlist' })).toBeEnabled()
    expect(wl.items).toHaveLength(MAX_ITEMS)
    expect(wl.items.some((i) => i.symbol === 'INFY')).toBe(false)
  })

  test('a holding (not an idea) has no save button on its stock page', async ({ page }) => {
    await setup(page, 'member')
    await fakeWatchlist(page)
    await openPage(page, '/trademind/stock/TCS')
    await expect(page.getByRole('heading', { level: 1, name: 'TCS' })).toBeVisible()
    await expect(page.getByTestId('save-to-watchlist')).toHaveCount(0)
  })
})
