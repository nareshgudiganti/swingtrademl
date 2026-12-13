// #350: the beginner and admin journeys, end to end, in the new look, against the fake backend
// (support/mockApi.ts). Fictional data only. Where a journey differs for the owner and a member, both are run.
import type { Page } from '@playwright/test'

import latestRun from './fixtures/brain-latest-run.json' with { type: 'json' }
import { mockApi, type Role } from './support/mockApi'
import { expect, openPage, test } from './support/test'

type Run = typeof latestRun

/** The nightly run, with INFY scored by the 5-day model and any other change a test needs. */
function run5d(change: (r: Run) => void = () => {}): Run {
  const r = structuredClone(latestRun)
  const infy = r.decisions.find((d) => d.symbol === 'INFY')! as Record<string, unknown>
  Object.assign(infy, { prediction_horizon_days: 5, model_name: 'swing_classifier', model_version: 'v2' })
  change(r)
  return r
}

async function setup(page: Page, role: Role, opts: { signedIn?: boolean; run?: Run } = {}) {
  const api = await mockApi(page, { role, signedIn: opts.signedIn })
  await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
  const run = opts.run ?? run5d()
  await page.route(
    (u) => u.pathname === '/api/v1/brain/runs/latest',
    (r) => r.fulfill({ json: run }),
  )
  return api
}

/** A watchlist that remembers what was added, like the real /me/watchlist (one person's own list). */
async function statefulWatchlist(page: Page) {
  const items: { symbol: string; name: string | null; added_at: string; removed_at: null; note: string | null }[] = []
  const posts: unknown[] = []
  const names: Record<string, string> = { INFY: 'Infosys (fictional test name)', ITC: 'ITC (fictional test name)' }
  await page.route(
    (u) => u.pathname === '/api/v1/me/watchlist' || u.pathname === '/api/v1/me/watchlist/search',
    async (r) => {
      const req = r.request()
      const url = new URL(req.url())
      if (url.pathname.endsWith('/search')) {
        const q = (url.searchParams.get('q') ?? '').toUpperCase()
        return r.fulfill({ json: Object.entries(names).filter(([s]) => s.startsWith(q)).map(([symbol, name]) => ({ symbol, name })) })
      }
      if (req.method() === 'POST') {
        const body = req.postDataJSON() as { symbol: string; note?: string }
        posts.push(body)
        const item = { symbol: body.symbol, name: names[body.symbol] ?? null, added_at: '2026-10-16T19:00:00+05:30', removed_at: null, note: body.note ?? null }
        items.push(item)
        return r.fulfill({ status: 201, json: item })
      }
      return r.fulfill({ json: { items, limit: 30 } })
    },
  )
  return { items, posts }
}

test.describe('#350 beginner: sign in, a 5-day idea and why', () => {
  test('member signs in, opens the 5-day INFY idea from Today, and its Why page shows the same score, word and run', async ({ page }) => {
    await setup(page, 'member', { signedIn: false })
    await page.goto('/signin')
    await page.getByLabel('Email or username').fill('ficto-member')
    await page.getByLabel('Password').fill('a-test-password')
    await page.getByRole('button', { name: 'Sign in', exact: true }).click()
    await expect(page).toHaveURL(/\/trademind$/)

    const card = page.getByTestId('top-ideas').getByRole('row').filter({ has: page.getByRole('link', { name: /INFY/ }) })
    await expect(card).toContainText('71')
    await expect(card).toContainText('BUY')
    await card.getByRole('link', { name: /INFY/ }).click()

    await expect(page).toHaveURL(/\/trademind\/stock\/INFY$/)
    await expect(page.getByText('5-day model score')).toBeVisible()
    await expect(page.getByText('Brain’s run on 16 Oct, 06:00 pm')).toBeVisible()
    await expect(page.getByTestId('brain-steps')).toBeVisible()

    await page.getByTestId('full-analysis-cta').click()
    await expect(page).toHaveURL(/\/trademind\/stock\/INFY\/analysis$/)
    await expect(page.getByText('71').first()).toBeVisible()
    // The 15-day plan and the 5-day score are honestly two separate rules.
    await expect(page.getByText(/has not been tested with it yet/).first()).toBeVisible()
  })
})

test.describe('#350 beginner: save to my watchlist', () => {
  for (const role of ['member', 'owner'] as const) {
    test(`${role}: finds INFY, adds it, and it shows on the list with tonight's word`, async ({ page }) => {
      await setup(page, role)
      const wl = await statefulWatchlist(page)
      await openPage(page, '/trademind/watchlist')
      await expect(page.getByRole('heading', { level: 1, name: 'My Watchlist' })).toBeVisible()
      await page.getByTestId('add-stock').click()
      await page.getByLabel('Search for a stock to add').fill('INF')
      const hits = page.getByTestId('search-hits')
      await expect(hits).toContainText('The brain checked it on its last run.')
      await hits.getByRole('button', { name: 'Add' }).click()

      const table = page.getByTestId('watch-table')
      const infyRow = table.getByRole('row').filter({ hasText: 'INFY' })
      await expect(infyRow).toHaveCount(1)
      // Tonight's word for INFY comes from the brain's last run (a BUY idea in the fixture), not from the list.
      await expect(infyRow).toContainText('BUY')
      expect(wl.posts).toEqual([{ symbol: 'INFY' }])
    })
  }
})

test.describe('#350 beginner: portfolio drill-down', () => {
  test('member: a held stock in the portfolio opens its stock page', async ({ page }) => {
    await setup(page, 'member')
    await openPage(page, '/trademind/portfolio')
    const held = page.getByTestId('held-table')
    await expect(held).toContainText('TCS')
    await held.getByRole('link', { name: /TCS/ }).click()
    await expect(page).toHaveURL(/\/trademind\/stock\/TCS$/)
    await expect(page.getByRole('heading', { level: 1, name: 'TCS' })).toBeVisible()
  })

  test('owner: the bot positions show the price paid and the stop for each holding', async ({ page }) => {
    await setup(page, 'owner')
    await openPage(page, '/trademind/positions')
    await expect(page.getByText('₹3,800.00').first()).toBeVisible()
    await expect(page.getByText('₹3,648').first()).toBeVisible()
    await page.getByRole('button', { name: 'RELIANCE MONITOR' }).click()
    await expect(page.getByText('₹1,334').first()).toBeVisible()
  })
})

test.describe('#350 beginner: report drill-down', () => {
  test('member: the evidence page opens its detail, and history lists the finished ideas', async ({ page }) => {
    await setup(page, 'member')
    await openPage(page, '/trademind/learn')
    const more = page.locator('details.tmn-more').first()
    await more.locator('summary').click()
    await expect(more).toHaveAttribute('open', '')
    await expect(page.getByText('Open the Observatory (owner only) →')).toHaveCount(0)

    await openPage(page, '/trademind/records')
    await expect(page.getByText('RELIANCE').first()).toBeVisible()
    await expect(page.getByText('TCS').first()).toBeVisible()
  })

  test('owner: history links to what the brain learned, and evidence links to the Observatory', async ({ page }) => {
    await setup(page, 'owner')
    await openPage(page, '/trademind/records')
    await expect(page.getByText('Step 8 · What the brain learned')).toBeVisible()
    await expect(page.getByRole('link', { name: 'See the evidence →' })).toBeVisible()
    await openPage(page, '/trademind/learn')
    await expect(page.getByRole('link', { name: 'Open the Observatory (owner only) →' })).toBeVisible()
  })
})

test.describe('#350 admin access', () => {
  test('owner: Admin & Safety opens, and People asks for the two-step code first', async ({ page }) => {
    await setup(page, 'owner')
    await openPage(page, '/trademind/admin')
    await expect(page.getByText('Admin & Safety')).toBeVisible()
    await expect(page.getByTestId('admin-status')).toBeVisible()
    await expect(page.getByTestId('admin-switches')).toBeVisible()

    await openPage(page, '/trademind/people')
    // Relies on the fake backend's contract (support/mockApi.ts): the owner is "not enrolled" for two-step
    // sign-in, so the console asks to set it up and shows no list. A real enrolled owner would see the code box.
    await expect(page.getByText(/two-step/i)).toBeVisible()
  })

  test('member: no Admin in the menu, and the Admin and People addresses go back to Today', async ({ page }) => {
    await setup(page, 'member')
    await openPage(page, '/trademind')
    await expect(page.getByTestId('nav-admin')).toHaveCount(0)
    for (const path of ['/trademind/admin', '/trademind/people']) {
      await openPage(page, path)
      await expect(page).toHaveURL(/\/trademind$/)
      await expect(page.getByText('Admin & Safety')).toHaveCount(0)
    }
  })
})

test.describe('#350 stale or missing evidence', () => {
  test('stale INFY prices are flagged on its stock page, and a missing score trail does not break the page', async ({ page }) => {
    const run = run5d((r) => {
      r.quality = { overall: { score: 0.6, fresh: false, issues: ['INFY prices are old.'] }, stale: ['INFY'] } as unknown as Run['quality']
    })
    const api = await setup(page, 'member', { run })
    await openPage(page, '/trademind/stock/INFY')
    await expect(page.getByTestId('brain-steps')).toContainText(/old prices/i)
    await expect(page.getByTestId('full-analysis-cta')).toBeVisible()
    // The brain's own score trail answered "nothing here" (404): the full analysis says in words that it is
    // showing the daily check's line instead, and keeps the brain's score today apart from that line.
    await page.getByTestId('full-analysis-cta').click()
    const monitor = page.getByTestId('score-monitor')
    await expect(monitor).toContainText('on each of the last days the daily check ran')
    await expect(monitor).toContainText('it is not a point on the daily line above')
    // D25: the Brain's own score trail stays owner-only, so a member's page does not ask for it (it would only answer
    // 403). The page above still reads in words, so nothing depended on that request.
    expect(api.unmocked.some((c) => c.includes('/brain/score-trail/INFY'))).toBe(false)
  })

  test('owner: Admin shows prices that are out of date', async ({ page }) => {
    await setup(page, 'owner')
    await openPage(page, '/trademind/admin')
    await expect(page.getByText('OUT OF DATE')).toBeVisible()
  })
})
