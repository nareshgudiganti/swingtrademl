// #296: at phone width (390 px) no page scrolls sideways at page level and no table or block is cut off at the screen
// edge. A wide table is allowed only inside its own horizontal scroller (overflow-x auto/scroll). Fake backend only.
import type { Page } from '@playwright/test'

import { mockApi } from './support/mockApi'
import { expect, test } from './support/test'

const W = 390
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

/** Visible elements whose right edge is past the screen and that no horizontal scroller or clip contains. */
async function cutOff(page: Page) {
  return page.evaluate((w) => {
    const bad: string[] = []
    const clipped = (el: Element) => {
      for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
        const o = getComputedStyle(p).overflowX
        if (o === 'auto' || o === 'scroll' || o === 'hidden' || o === 'clip') return true
      }
      return false
    }
    for (const el of Array.from(document.querySelectorAll('body *'))) {
      const r = el.getBoundingClientRect()
      if (r.width === 0 || r.height === 0) continue
      const cs = getComputedStyle(el)
      if (cs.position === 'fixed' || cs.visibility === 'hidden') continue
      if (r.right > w + 1 && !clipped(el)) {
        bad.push(`${el.tagName.toLowerCase()}${el.className && typeof el.className === 'string' ? '.' + el.className.split(' ').join('.') : ''} right=${Math.round(r.right)}`)
      }
    }
    return bad.slice(0, 8)
  }, W)
}

for (const look of ['new', 'classic'] as const) {
  test.describe(`phone width, ${look} look`, () => {
    test.use({ viewport: { width: W, height: 844 }, isMobile: true, hasTouch: true })
    for (const [name, path] of Object.entries(ROUTES)) {
      test(`${name} fits 390 px`, async ({ page }) => {
        await mockApi(page)
        await page.addInitScript((l) => localStorage.setItem('tm-look', l), look)
        await page.goto(path)
        await page.waitForLoadState('networkidle')
        await page.waitForTimeout(400)
        const scrollW = await page.evaluate(() => document.documentElement.scrollWidth)
        expect(scrollW, `${name} (${look}) scrolls sideways`).toBeLessThanOrEqual(W)
        expect(await cutOff(page), `${name} (${look}) has cut-off parts`).toEqual([])
      })
    }
  })
}
