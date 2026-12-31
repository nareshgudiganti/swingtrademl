// M4 screen acceptance (#227 Today/Discover/Scanner, #296 mobile): the gaps listed in
// docs/ai/ops/M4-ACCEPTANCE-TEST-PLAN-2026-12-11.md, as browser tests on the existing fake backend and fixtures.
// Fictional data only; nothing reaches production. Three kinds of account, two widths, and the states a screen must
// answer in plain words: loading, no run yet, stale, and refused.
//
// Tests tagged "known follow-up" pin a value the screen still works out in the browser. They PASS today by design: they
// document current behaviour so the post-release contract work (#927 / #928 / #929) can replace the computation and then
// flip the assertion to the server's value. They are not failures.
import type { Page } from '@playwright/test'

import latestRunFixture from './fixtures/brain-latest-run.json' with { type: 'json' }
import discoverRun from './fixtures/discover-run.json' with { type: 'json' }
import { mockApi } from './support/mockApi'
import { expect, test } from './support/test'

type Mode = 'owner' | 'member+trademind' | 'member-without-trademind'
const MODES: Mode[] = ['owner', 'member+trademind', 'member-without-trademind']
const WIDTHS = [
  { label: 'desktop 1280', width: 1280, height: 900 },
  { label: 'phone 375', width: 375, height: 800 },
] as const

/** Owner-only routes: a plan account never asks for them (they would only answer 403). */
const OWNER_ONLY = [/\/strategies/, /\/groww\/history\//, /\/ml\/score-recipes\//, /\/market\/session/, /\/brain\/score-trail\//, /\/admin\//]

const json = (body: unknown, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) })

/** Fake backend, new look, and the account kind. A member without trademind.view holds a plan with no TradeMind. */
async function account(page: Page, mode: Mode) {
  const asked: string[] = []
  page.on('request', (r) => {
    const p = new URL(r.url()).pathname
    if (p.startsWith('/api/v1/') && OWNER_ONLY.some((re) => re.test(p))) asked.push(p)
  })
  await mockApi(page, { role: mode === 'owner' ? 'owner' : 'member' })
  await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
  if (mode === 'member-without-trademind') {
    await page.route(
      (u) => u.pathname === '/api/v1/me/plan',
      (r) => r.fulfill(json({ plan: 'free', unrestricted: false, can_manage_plans: false, can_see_real_account: false, plans_enabled: true, brain_enabled: true, previewing: false, features: ['picks', 'regime'], limits: {} })),
    )
    await page.route(
      (u) => u.pathname === '/api/v1/me/capabilities',
      (r) => r.fulfill(json({ plan: 'free', unrestricted: false, previewing: false, capabilities: { 'trademind.view': { allowed: false, reason: 'plan' } } })),
    )
  }
  return asked
}

const sideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
const latest = (page: Page, answer: (route: import('@playwright/test').Route) => Promise<void> | void) =>
  page.route('**/api/v1/brain/runs/latest**', answer)

const TODAY = '/trademind'
const DISCOVER = '/trademind/opportunities'
const todayReady = (page: Page) => expect(page.getByText(/Good (morning|afternoon|evening)/)).toBeVisible()
const discoverReady = (page: Page) => expect(page.getByText('Every stock the brain checked on its last run')).toBeVisible()

for (const w of WIDTHS) {
  test.describe(`M4 acceptance, ${w.label}`, () => {
    test.use({ viewport: { width: w.width, height: w.height } })

    // ---------------------------------------------------------------- who sees what
    for (const mode of MODES) {
      for (const [name, path, ready] of [['Today', TODAY, todayReady], ['Discover', DISCOVER, discoverReady]] as const) {
        test(`${name}: ${mode}`, async ({ page }) => {
          const asked = await account(page, mode)
          await page.goto(path)
          if (mode === 'member-without-trademind') {
            // No TradeMind in the plan: the person goes back to their own plan's page and asks for nothing owner-only.
            await expect(page).toHaveURL(/\/home$/)
          } else {
            await ready(page)
            await expect(page).toHaveURL(new RegExp(`${path}$`))
          }
          await page.waitForLoadState('networkidle')
          if (mode !== 'owner') expect(asked, 'owner-only routes asked by a plan account').toEqual([])
          expect(await sideways(page), 'sideways scroll').toBeLessThanOrEqual(1)
        })
      }
    }

    // ---------------------------------------------------------------- states, Today
    for (const mode of ['owner', 'member+trademind'] as const) {
      test.describe(`Today states: ${mode}`, () => {
        test('loading: says so, then shows the run', async ({ page }) => {
          await account(page, mode)
          await latest(page, async (r) => {
            await new Promise((ok) => setTimeout(ok, 2500))
            await r.fulfill(json(latestRunFixture))
          })
          await page.goto(TODAY)
          await expect(page.getByText('Loading the brain…')).toBeVisible()
          await todayReady(page)
          await expect(page.getByText('Loading the brain…')).toHaveCount(0)
        })

        test('no run yet: says "No run yet"', async ({ page }) => {
          await account(page, mode)
          await latest(page, (r) => r.fulfill(json({ detail: 'The brain has not run yet.' }, 404)))
          await page.goto(TODAY)
          await expect(page.getByText('No run yet', { exact: true })).toBeVisible()
        })

        test('stale run: the page names the day of the run it shows', async ({ page }) => {
          await account(page, mode)
          const old = { ...latestRunFixture, started_at: '2026-11-20T13:20:00Z', as_of: '2026-11-20T13:20:00Z', quality: { overall: { score: 0.5, fresh: false, issues: ['Prices are old.'] }, stale: ['INFY'] } }
          await latest(page, (r) => r.fulfill(json(old)))
          await page.goto(TODAY)
          await todayReady(page)
          await expect(page.getByText(/last nightly Brain decision \(20 Nov 2026, 6:50 pm IST\)/).first()).toBeVisible()
        })

        test('refused (403): a plain sentence, not a blank page', async ({ page }) => {
          await account(page, mode)
          await latest(page, (r) => r.fulfill(json({ detail: 'Not in your plan.' }, 403)))
          await page.goto(TODAY)
          await expect(page.getByText('Your account does not include the brain.')).toBeVisible()
          expect(await sideways(page)).toBeLessThanOrEqual(1)
        })
      })

      test.describe(`Discover states: ${mode}`, () => {
        test('refused run (403): a plain sentence', async ({ page }) => {
          await account(page, mode)
          await latest(page, (r) => r.fulfill(json({ detail: 'Not in your plan.' }, 403)))
          await page.goto(DISCOVER)
          await expect(page.getByText('Your account does not include the brain.')).toBeVisible()
        })

        test('the stored-readings read refused (403): the list still shows, nothing breaks', async ({ page }) => {
          await account(page, mode)
          await latest(page, (r) => r.fulfill(json(discoverRun)))
          await page.route(
            (u) => u.pathname === '/api/v1/ml/stock-intelligence',
            (r) => r.fulfill(json({ detail: 'Not in your plan.' }, 403)),
          )
          await page.goto(DISCOVER)
          await discoverReady(page)
          await expect(page.getByTestId('discover-table')).toBeVisible()
          expect(await sideways(page)).toBeLessThanOrEqual(1)
        })

        test('loading: says so while the run is slow', async ({ page }) => {
          await account(page, mode)
          await latest(page, async (r) => {
            await new Promise((ok) => setTimeout(ok, 2500))
            await r.fulfill(json(discoverRun))
          })
          await page.goto(DISCOVER)
          await expect(page.getByText(/Loading/).first()).toBeVisible()
          await discoverReady(page)
        })
      })
    }

    // ---------------------------------------------------------------- real-size data on a phone
    test('a big run (120 ideas, long names) does not push Today or Discover sideways', async ({ page }) => {
      await account(page, 'member+trademind')
      const base = (discoverRun as { decisions: Record<string, unknown>[] }).decisions
      const decisions = Array.from({ length: 120 }, (_, i) => ({ ...base[i % base.length], id: 5000 + i, symbol: `FICTOLONGNAME${String(i).padStart(3, '0')}` }))
      const big = { ...discoverRun, decisions }
      await latest(page, (r) => r.fulfill(json(big)))
      await page.goto(DISCOVER)
      await discoverReady(page)
      expect(await sideways(page), 'Discover sideways scroll').toBeLessThanOrEqual(1)
      await page.goto(TODAY)
      await todayReady(page)
      expect(await sideways(page), 'Today sideways scroll').toBeLessThanOrEqual(1)
    })

    // ---------------------------------------------------------------- known follow-ups (not failures)
    test('known follow-up: the idea counts on Today are worked out in the browser from the run (#927)', async ({ page }) => {
      test.info().annotations.push({ type: 'known-follow-up', description: '#927: idea counts and rank are computed client-side (ideaCounts, scoreRank). When the server serves them, assert its values here.' })
      await account(page, 'owner')
      await page.goto(TODAY)
      await todayReady(page)
      await expect(page.getByText(/1 new buy idea today/)).toBeVisible()
    })

    test('known follow-up: the word counts on Discover come from the run in the browser (#927)', async ({ page }) => {
      test.info().annotations.push({ type: 'known-follow-up', description: '#927: the All / BUY / WATCH / WAIT / AVOID counts are counted client-side from the run.' })
      await account(page, 'owner')
      await latest(page, (r) => r.fulfill(json(discoverRun)))
      await page.goto(DISCOVER)
      await discoverReady(page)
      await expect(page.getByTestId('discover-filters')).toContainText('BUY')
    })

    test('known follow-up: the stock page score card shows a rising/easing mark worked out in the browser (#928)', async ({ page }) => {
      test.info().annotations.push({ type: 'known-follow-up', description: '#928: scoreMove and the Buy level are derived client-side. When served, assert the server values here.' })
      await account(page, 'owner')
      await page.goto('/trademind/stock/INFY')
      await expect(page.getByText('5-day model score')).toBeVisible()
      await expect(page.getByText('out of 100').first()).toBeVisible()
    })
  })
}
