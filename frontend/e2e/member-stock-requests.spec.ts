// A member's plan refuses candles, the score trail, score recipes, strategies, Groww history and the market session,
// so the stock page must not even ask for them (they only fail with 403). The owner still gets them. Fake backend only.
import { mockApi } from './support/mockApi'
import { expect, test } from './support/test'

const REFUSED = [/\/market-data\/candles\//, /\/ml\/score-trail\//, /\/ml\/score-recipes\//, /\/strategies/, /\/groww\/history\//, /\/market\/session/]

async function stockRequests(page: import('@playwright/test').Page, role: 'owner' | 'member') {
  const asked: string[] = []
  page.on('request', (r) => {
    const u = new URL(r.url())
    if (u.pathname.startsWith('/api/v1/') && REFUSED.some((re) => re.test(u.pathname))) asked.push(u.pathname)
  })
  await mockApi(page, { role })
  await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
  await page.goto('/trademind/stock/INFY')
  await page.waitForLoadState('networkidle')
  await page.waitForTimeout(800)
  return asked
}

test('a member opening a stock page asks for none of the routes the plan refuses', async ({ page }) => {
  expect(await stockRequests(page, 'member')).toEqual([])
})

test('the owner still gets them (so the check above can see a request)', async ({ page }) => {
  const asked = await stockRequests(page, 'owner')
  expect(asked.some((p) => p.includes('/market-data/candles/'))).toBe(true)
})
