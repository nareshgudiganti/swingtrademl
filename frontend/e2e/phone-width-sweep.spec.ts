// #296: at phone width (390 px) no page scrolls sideways at page level and no table or block is cut off at the screen
// edge. A wide table is allowed only inside its own horizontal scroller (overflow-x auto/scroll). Fake backend only.
// The fit rule itself is in support/phoneFit.ts (shared with the full-size and classic-member phone specs).
import { mockApi } from './support/mockApi'
import { expectFits, openLook, PHONE_USE } from './support/phoneFit'
import { test } from './support/test'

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
