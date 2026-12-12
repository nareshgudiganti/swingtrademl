// A member's plan decides which stock-page routes may be asked for, as the server's capability registry says
// (GET /me/capabilities). Routes closed to the plan must not even be requested (they only fail with 403). A plan that
// grants trademind.view (D25) also gets candles and the model score trail; one that does not gets neither and the
// page says "Not included in your plan". Fake backend only.
import type { Page } from '@playwright/test'

import { mockApi } from './support/mockApi'
import { expect, test } from './support/test'

const OWNER_ONLY = [/\/strategies/, /\/groww\/history\//, /\/ml\/score-recipes\//, /\/market\/session/, /\/brain\/score-trail\//, /\/market-data\/snapshot\//, /\/beginner\/stock\//]
const D25 = [/\/market-data\/candles\//, /\/ml\/score-trail\//]

async function stockRequests(page: Page, role: 'owner' | 'member', granted?: boolean) {
  const asked: string[] = []
  page.on('request', (r) => {
    const u = new URL(r.url())
    if (u.pathname.startsWith('/api/v1/')) asked.push(u.pathname)
  })
  await mockApi(page, { role })
  if (granted !== undefined) {
    // What the server's capability registry says for this plan.
    await page.route(
      (u) => u.pathname === '/api/v1/me/capabilities',
      (r) =>
        r.fulfill({
          json: { plan: 'pro', unrestricted: false, previewing: false, capabilities: { 'trademind.view': { allowed: granted, reason: granted ? null : 'plan' } } },
        }),
    )
  }
  await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
  await page.goto('/trademind/stock/INFY')
  await page.waitForLoadState('networkidle')
  await page.waitForTimeout(800)
  return asked
}

const hit = (asked: string[], res: RegExp[]) => asked.filter((p) => res.some((re) => re.test(p)))

test('a member whose plan grants trademind.view asks for candles, and for none of the owner-only routes', async ({ page }) => {
  const asked = await stockRequests(page, 'member', true)
  expect(hit(asked, OWNER_ONLY)).toEqual([])
  expect(hit(asked, [D25[0]!]).length).toBeGreaterThan(0)
})

test('a member whose plan does not grant it asks for none of the six routes', async ({ page }) => {
  const asked = await stockRequests(page, 'member', false)
  expect(hit(asked, [...OWNER_ONLY, ...D25])).toEqual([])
})

test('the owner still gets them (so the checks above can see a request)', async ({ page }) => {
  const asked = await stockRequests(page, 'owner')
  expect(asked.some((p) => p.includes('/market-data/candles/'))).toBe(true)
})
