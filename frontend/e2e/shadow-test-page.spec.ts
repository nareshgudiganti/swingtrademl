// Shadow Test (/trademind/shadow-test, owner only, New look only), in a real browser: every ranked stock followed for up
// to 15 trading days, bought or not, to answer "do higher-ranked stocks perform better?". Read only. The server
// decides the verdict and counts only FINISHED ideas; the page shows what it is given, keeps running ideas apart
// ("Open ideas do not count as completed outcomes") and never sends anything. Fake backend, fictional figures.
//
// This checks the screen only. That the server itself refuses everyone but the owner is covered by
// backend/tests/test_shadow_test.py::test_route_is_owner_only_and_read_only.
import type { Page } from '@playwright/test'

import type { ShadowTestView } from '../src/api/types'
import { mockApi, type Role } from './support/mockApi'
import { expect, openPage, test } from './support/test'

const json = (body: unknown, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) })

const VIEW: ShadowTestView = {
  as_of: '2026-12-22T12:00:00Z',
  label: 'Practice record from the brain’s stored runs.',
  verdict: {
    state: 'reviewable',
    headline: 'Top 5 did better so far',
    detail: 'Over 34 completed days the top 5 averaged +8.2% against −4.0% for ranks 6-20. A description, not a promise.',
    days_done: 34,
    days_needed: 30,
  },
  totals: { running: 3, finished: 3, target: 2, stop: 1 },
  groups: [
    { group: 'Top 5', finished: 2, target: 2, stop: 0, average_pct: 8.2 },
    { group: 'Ranks 6-20', finished: 1, target: 0, stop: 1, average_pct: -4 },
    { group: 'Rank 21+', finished: 0, target: 0, stop: 0, average_pct: null },
  ],
  running: [
    { symbol: 'TCS', rank: 7, group: 'Ranks 6-20', score: 0.61, word: 'WATCH', ranked_on: '2026-12-10', paper_bought: false, day: 9, today_pct: -0.8, since_pct: -2.1, position: 0.15, price_not_updated: false },
    { symbol: 'INFY', rank: 1, group: 'Top 5', score: 0.74, word: 'TRADE', ranked_on: '2026-12-16', paper_bought: true, day: 4, today_pct: 1.2, since_pct: 3.4, position: 0.62, price_not_updated: false },
    { symbol: 'ITC', rank: 23, group: 'Rank 21+', score: 0.4, word: 'WAIT', ranked_on: '2026-12-19', paper_bought: false, day: 2, today_pct: null, since_pct: 0, position: null, price_not_updated: true },
  ],
  finished: [
    { symbol: 'SBIN', rank: 12, group: 'Ranks 6-20', ranked_on: '2026-11-24', ended_on: '2026-11-26', outcome: 'stop', result_pct: -4, days: 2, paper_bought: false },
    { symbol: 'HDFCBANK', rank: 2, group: 'Top 5', ranked_on: '2026-11-20', ended_on: '2026-11-27', outcome: 'target', result_pct: 8.1, days: 5, paper_bought: true },
    { symbol: 'RELIANCE', rank: 4, group: 'Top 5', ranked_on: '2026-11-21', ended_on: null, outcome: 'timeout', result_pct: 0.6, days: null, paper_bought: false },
  ],
  how: [
    'Each night the brain ranks every scanned stock.',
    'Every ranked stock is followed for up to 15 trading days, bought or not.',
    'A record ends at the target, the stop or day 15.',
  ],
}

const TOO_EARLY: ShadowTestView = {
  ...VIEW,
  verdict: { state: 'too_early', headline: 'Too early to say', detail: 'Only 12 of 30 completed ranking days so far.', days_done: 12, days_needed: 30 },
}

type Opts = { view?: ShadowTestView; fails?: boolean; brainOff?: boolean }

/** GET /brain/shadow-test (recorded), plus a switched-off brain when asked. Records every request that is not a read. */
async function setup(page: Page, role: Role = 'owner', o: Opts = {}) {
  await mockApi(page, { role })
  const reads: string[] = []
  const writes: string[] = []
  page.on('request', (r) => {
    if (r.url().includes('/api/v1/') && r.method() !== 'GET') writes.push(`${r.method()} ${new URL(r.url()).pathname}`)
  })
  if (o.brainOff) {
    for (const p of ['/api/v1/brain/runs/latest', '/api/v1/brain/health']) {
      await page.route((u) => u.pathname === p, (r) => r.fulfill(json({ detail: 'Not Found' }, 404)))
    }
  }
  await page.route(
    (u) => u.pathname === '/api/v1/brain/shadow-test',
    (r) => {
      reads.push(r.request().method())
      return o.fails ? r.fulfill(json({ detail: 'boom' }, 500)) : r.fulfill(json(o.view ?? VIEW))
    },
  )
  return { reads, writes }
}

const look = (page: Page, which: 'new' | 'classic') => page.addInitScript((l) => localStorage.setItem('tm-look', l), which)
const running = (page: Page) => page.getByTestId('shadow-running')
const finished = (page: Page) => page.getByTestId('shadow-finished')
const firstCells = (table: ReturnType<typeof running>) => table.locator('tbody tr td:first-child a')

async function openShadow(page: Page) {
  await openPage(page, '/trademind/shadow-test')
  await expect(page.getByRole('heading', { name: 'Do higher-ranked stocks perform better?' })).toBeVisible()
}

test.describe('Shadow Test', () => {
  test('owner: the verdict, the totals and the rank groups come from the server, read only', async ({ page }) => {
    await look(page, 'new')
    const { reads, writes } = await setup(page)
    await openShadow(page)
    await expect(page.getByTestId('nav-shadow')).toBeVisible()
    await expect(page.getByText('We follow ranked stocks for up to 15 trading days, bought or skipped.')).toBeVisible()
    await expect(page.getByTestId('shadow-label')).toHaveText('Tracking only')
    await expect(page.getByTestId('shadow-paper')).toHaveText('Paper stage · practice money')
    await expect(page.getByTestId('shadow-note')).toHaveText(
      'Practice record from the brain’s stored runs. Last close, not live: updated after market close (22 Dec 2026).',
    )

    const verdict = page.getByTestId('shadow-verdict')
    await expect(verdict).toHaveAttribute('data-state', 'reviewable')
    await expect(verdict).toContainText('Ready to review')
    await expect(verdict).toContainText('Top 5 did better so far')
    await expect(verdict).toContainText('A description, not a promise.')
    await expect(verdict).toContainText('34 / 30completed ranking days')
    await expect(verdict.getByRole('img', { name: '34 of 30 days' }).locator('i')).toHaveAttribute('style', /width: 100%/)
    await expect(verdict).toContainText('A review checkpoint, not a pass guarantee.')

    // Running ideas are counted apart: target and stop are shares of the FINISHED ideas only.
    await expect(page.getByTestId('shadow-totals').locator('.sp-stat')).toHaveText([
      '3RunningCurrently being tracked.',
      '3FinishedCompleted tracking (target, stop or day 15).',
      '2 of 3Target reached (67%)Finished ideas that hit +8%.',
      '1 of 3Stop reached (33%)Finished ideas that hit −4%.',
    ])

    const groups = page.getByTestId('shadow-groups')
    await expect(groups).toContainText('Finished ideas only, grouped by rank when first tracked. Returns are before costs.')
    await expect(groups.locator('thead th')).toHaveText(['Original rank', 'Finished', 'Target +8%', 'Stop −4%', 'Average result'])
    await expect(groups.locator('tbody tr')).toHaveText([
      'Top 522 / 2 (100%)0 / 2 (0%)+8.2%',
      'Ranks 6-2010 / 1 (0%)1 / 1 (100%)−4.0%',
      // Nothing finished yet: no share and no average, never a made-up 0%.
      'Rank 21+00 / 00 / 0—',
    ])

    await expect(page.getByTestId('shadow-how').locator('li')).toHaveText(VIEW.how)
    await expect(page.getByTestId('shadow-how')).toContainText('Tracking does not change trades. The score is a ranking, not a chance of profit.')
    expect(reads).toEqual(['GET'])
    expect(writes).toEqual([])
  })

  test('owner: under the review threshold the verdict says the evidence is still building', async ({ page }) => {
    await look(page, 'new')
    await setup(page, 'owner', { view: TOO_EARLY })
    await openShadow(page)
    const verdict = page.getByTestId('shadow-verdict')
    await expect(verdict).toHaveAttribute('data-state', 'too_early')
    await expect(verdict).toContainText('Evidence building')
    await expect(verdict).not.toContainText('Ready to review')
    await expect(verdict).toContainText('Too early to say')
    await expect(verdict).toContainText('Only 12 of 30 completed ranking days so far.')
    await expect(verdict).toContainText('12 / 30completed ranking days')
    await expect(verdict.getByRole('img', { name: '12 of 30 days' }).locator('i')).toHaveAttribute('style', /width: 40%/)
  })

  test('owner: running ideas show their move, where they sit between stop and target, and a missing price plainly', async ({ page }) => {
    await look(page, 'new')
    await setup(page)
    await openShadow(page)
    await expect(page.getByTestId('shadow-tab-running')).toHaveText('Running (3)')
    await expect(page.getByTestId('shadow-tab-running')).toHaveAttribute('aria-selected', 'true')
    await expect(page.getByTestId('shadow-tab-finished')).toHaveText('Finished (3)')
    const t = running(page)
    await expect(t.locator('thead th')).toHaveText([/^Stock/, /^Original rank/, /^Daily change/, /^Since ranked/, 'Stop-to-target position', /^Trading days/, /^Paper bought/])

    const infy = t.locator('tbody tr').filter({ hasText: 'INFY' })
    await expect(infy.locator('td').nth(1)).toHaveText('#1')
    await expect(infy.locator('td').nth(2)).toHaveText('+1.2%')
    await expect(infy.locator('td').nth(2)).toHaveClass(/sp-pos/)
    await expect(infy.locator('td').nth(3)).toHaveText('+3.4%')
    await expect(infy.getByRole('img', { name: '+3.4% since ranked, between the −4% stop and the +8% target' })).toBeVisible()
    await expect(infy.locator('.sh-dot')).toHaveAttribute('style', /left: 62%/)
    await expect(infy.locator('td').nth(5)).toHaveText('4 / 15')
    await expect(infy.locator('td').nth(6)).toHaveText('Yes')

    const tcs = t.locator('tbody tr').filter({ hasText: 'TCS' })
    await expect(tcs.locator('td').nth(2)).toHaveText('−0.8%')
    await expect(tcs.locator('td').nth(2)).toHaveClass(/sp-neg/)
    await expect(tcs.locator('td').nth(6)).toHaveText('No')

    // No last candle: "price not updated" instead of a daily move, and no position bar.
    const itc = t.locator('tbody tr').filter({ hasText: 'ITC' })
    await expect(itc.locator('td').nth(2)).toHaveText('price not updated')
    await expect(itc.locator('td').nth(3)).toHaveText('0.0%')
    await expect(itc.locator('td').nth(4)).toHaveText('—')
    await expect(itc.getByRole('img')).toHaveCount(0)

    await expect(page.getByTestId('shadow-open-note')).toHaveText('Open ideas do not count as completed outcomes.')
    await firstCells(t).filter({ hasText: 'INFY' }).first().click()
    await expect(page).toHaveURL(/\/trademind\/stock\/INFY$/)
  })

  test('owner: finished ideas show when they were ranked and ended, how, the result and how long it took', async ({ page }) => {
    await look(page, 'new')
    await setup(page)
    await openShadow(page)
    await page.getByTestId('shadow-tab-finished').click()
    await expect(page.getByTestId('shadow-tab-finished')).toHaveAttribute('aria-selected', 'true')
    await expect(page.getByTestId('shadow-tab-running')).toHaveAttribute('aria-selected', 'false')
    await expect(running(page)).toHaveCount(0)
    const rows = finished(page).locator('tbody tr')
    const cells = async (symbol: string) => rows.filter({ hasText: symbol }).locator('td').allInnerTexts()
    expect((await cells('HDFCBANK')).slice(1)).toEqual(['#2', '20 Nov 2026', '27 Nov 2026', 'Reached +8%', '+8.1%', '5 days', 'Yes'])
    expect((await cells('SBIN')).slice(1)).toEqual(['#12', '24 Nov 2026', '26 Nov 2026', 'Hit −4% stop', '−4.0%', '2 days', 'No'])
    // No end date or day count stored: shown blank / as a dash, not guessed.
    expect((await cells('RELIANCE')).slice(1)).toEqual(['#4', '21 Nov 2026', '', 'Ran out of time (day 15)', '+0.6%', '—', 'No'])
    await expect(rows.filter({ hasText: 'SBIN' }).locator('td').nth(5)).toHaveClass(/sp-neg/)
    await expect(page.getByTestId('shadow-open-note')).toBeVisible()
  })

  test('owner: search, rank group and paper-bought filters narrow the list; the tab counts stay whole', async ({ page }) => {
    await look(page, 'new')
    await setup(page)
    await openShadow(page)
    const t = running(page)
    const names = t.locator('tbody tr td:first-child')

    await page.getByRole('combobox', { name: 'Rank group' }).selectOption('Top 5')
    await expect(names).toHaveText([/^INFY/])
    await page.getByRole('combobox', { name: 'Rank group' }).selectOption('all')
    await page.getByRole('combobox', { name: 'Paper bought' }).selectOption('no')
    await expect(names).toHaveText([/^TCS/, /^ITC/])
    await page.getByRole('combobox', { name: 'Paper bought' }).selectOption('yes')
    await expect(names).toHaveText([/^INFY/])
    await page.getByRole('combobox', { name: 'Paper bought' }).selectOption('all')

    await page.getByRole('textbox', { name: 'Search stocks' }).fill(' inf ')
    await expect(names).toHaveText([/^INFY/])
    await page.getByRole('textbox', { name: 'Search stocks' }).fill('ZZZ')
    await expect(page.getByTestId('shadow-empty')).toHaveText('Nothing is running for this filter.')
    await expect(page.getByTestId('shadow-tab-running')).toHaveText('Running (3)')
    await page.getByTestId('shadow-tab-finished').click()
    await expect(page.getByTestId('shadow-empty')).toHaveText('Nothing has finished for this filter.')

    // The filters apply to the finished list too.
    await page.getByRole('textbox', { name: 'Search stocks' }).fill('')
    await page.getByRole('combobox', { name: 'Rank group' }).selectOption('Ranks 6-20')
    await expect(finished(page).locator('tbody tr td:first-child')).toHaveText([/^SBIN/])
  })

  test('owner: column headers sort the running list both ways and say which way', async ({ page }) => {
    await look(page, 'new')
    await setup(page)
    await openShadow(page)
    const t = running(page)
    const names = t.locator('tbody tr td:first-child')
    await expect(names).toHaveText([/^TCS/, /^INFY/, /^ITC/])

    const rank = t.getByRole('columnheader', { name: /Original rank/ })
    await rank.getByRole('button').click()
    await expect(rank).toHaveAttribute('aria-sort', 'ascending')
    await expect(names).toHaveText([/^INFY/, /^TCS/, /^ITC/])
    await rank.getByRole('button').click()
    await expect(rank).toHaveAttribute('aria-sort', 'descending')
    await expect(names).toHaveText([/^ITC/, /^TCS/, /^INFY/])

    const since = t.getByRole('columnheader', { name: /Since ranked/ })
    await since.getByRole('button').click()
    await expect(rank).toHaveAttribute('aria-sort', 'none')
    await expect(since).toHaveAttribute('aria-sort', 'descending')
    await expect(names).toHaveText([/^INFY/, /^ITC/, /^TCS/])
  })

  test('owner: a failed answer and a switched-off brain each say so, and no figures are shown', async ({ page }) => {
    await look(page, 'new')
    await setup(page, 'owner', { fails: true })
    await openPage(page, '/trademind/shadow-test')
    await expect(page.getByTestId('shadow-error')).toHaveText('The Shadow Test could not be loaded right now.')
    await expect(page.getByTestId('shadow-verdict')).toHaveCount(0)

    await page.unrouteAll({ behavior: 'ignoreErrors' })
    const { reads } = await setup(page, 'owner', { brainOff: true })
    await openPage(page, '/trademind/shadow-test')
    await expect(page.getByText('The brain is switched off on this server.')).toBeVisible()
    await expect(page.getByTestId('shadow-verdict')).toHaveCount(0)
    // With the brain off the page does not even ask for the Shadow Test.
    expect(reads).toEqual([])
  })

  test('at 375 px the page does not scroll sideways', async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 800 })
    await look(page, 'new')
    await setup(page)
    await openShadow(page)
    await expect(running(page)).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  })

  for (const role of ['member', 'tester'] as const) {
    test(`${role}: no Shadow Test in the menu, the address goes to Today, and nothing is asked for`, async ({ page }) => {
      await look(page, 'new')
      const { reads, writes } = await setup(page, role)
      await openPage(page, '/trademind/shadow-test')
      await expect(page).toHaveURL(/\/trademind$/)
      await expect(page.getByTestId('nav-shadow')).toHaveCount(0)
      await expect(page.getByRole('heading', { name: 'Do higher-ranked stocks perform better?' })).toHaveCount(0)
      expect(reads).toEqual([])
      expect(writes).toEqual([])
    })
  }

  test('owner on the Classic look: the page is New look only, so the address goes to Today and nothing is asked for', async ({ page }) => {
    await look(page, 'classic')
    const { reads } = await setup(page)
    await openPage(page, '/trademind/shadow-test')
    await expect(page).toHaveURL(/\/trademind$/)
    await expect(page.getByRole('heading', { name: 'Do higher-ranked stocks perform better?' })).toHaveCount(0)
    expect(reads).toEqual([])
  })
})
