// #296: at phone width (390 px) no page scrolls sideways at page level and no table or block is cut off at the screen
// edge. A wide table is allowed only inside its own horizontal scroller (overflow-x auto/scroll). Fake backend only.
// The fit rule itself is in support/phoneFit.ts (shared with the full-size and classic-member phone specs).
import { mockApi } from './support/mockApi'
import { expectFits, openLook, openNewLook, PHONE_USE } from './support/phoneFit'
import { expect, test } from './support/test'

const ROUTES: Record<string, string> = {
  Today: '/trademind',
  Discover: '/trademind/opportunities',
  'Stock page': '/trademind/stock/INFY',
  Portfolio: '/trademind/portfolio',
  'Bot positions': '/trademind/positions',
  'My Watchlist': '/trademind/watchlist',
  Records: '/trademind/records',
  'Paper journal': '/trademind/paper-observatory',
}

for (const look of ['new', 'classic'] as const) {
  test.describe(`phone width, ${look} look`, () => {
    test.use(PHONE_USE)
    for (const [name, path] of Object.entries(ROUTES)) {
      test(`${name} fits 390 px`, async ({ page }) => {
        await mockApi(page)
        await openLook(page, path, look)
        await expectFits(page, `${name} (${look})`)
      })
    }
  })
}

// R05-T01: the member TradeMind pages the 8-page sweep above does not open, new look only (the live app shows no
// other), as a member. Each test first proves the real page drew (not a redirect to Today, not an error card).
const MEMBER_PAGES: { name: string; path: string; marker: string }[] = [
  { name: 'Market', path: '/trademind/market', marker: '[data-page="market-new"]' },
  { name: 'Picks', path: '/trademind/dashboard', marker: '[data-focus="picks"]' },
  { name: 'Learn', path: '/trademind/learn', marker: '[data-page="evidence-new"]' },
  { name: 'Account', path: '/trademind/account', marker: '[data-testid="account-page"]' },
  { name: 'Why (AI)', path: '/trademind/ai', marker: 'text=AI Reasoning Details' },
  { name: 'Why (AI), one stock', path: '/trademind/ai/INFY', marker: 'text=AI Reasoning Details' },
]

test.describe('phone width, member pages, new look', () => {
  test.use(PHONE_USE)
  for (const { name, path, marker } of MEMBER_PAGES) {
    test(`${name} fits 390 px (member)`, async ({ page }) => {
      await mockApi(page, { role: 'member' })
      await openNewLook(page, path)
      await expect(page).toHaveURL(new RegExp(`${path.replace(/[()]/g, '\\$&')}$`))
      await expect(page.locator(marker).first()).toBeVisible()
      await expectFits(page, `${name} (member)`)
    })
  }
})
