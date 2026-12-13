// #296 / R05-T01: the phone "fits" rule, shared by the phone-width specs. At phone width (390 px) no page scrolls
// sideways at page level and no table or block is cut off at the screen edge. A wide table is allowed only inside its
// own horizontal scroller (overflow-x auto/scroll) or clip.
import type { Page } from '@playwright/test'

import { expect } from './test'

export const PHONE = { width: 390, height: 844 } as const
export const PHONE_USE = { viewport: PHONE, isMobile: true, hasTouch: true }

/** Visible elements whose right edge is past the screen and that no horizontal scroller or clip contains. */
export async function cutOff(page: Page): Promise<string[]> {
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
  }, PHONE.width)
}

/** The page does not scroll sideways and nothing is cut off at the right edge. */
export async function expectFits(page: Page, label: string): Promise<void> {
  const scrollW = await page.evaluate(() => document.documentElement.scrollWidth)
  expect(scrollW, `${label} scrolls sideways`).toBeLessThanOrEqual(PHONE.width)
  expect(await cutOff(page), `${label} has cut-off parts`).toEqual([])
}

/** Open a TradeMind page in the new look (the only look the live app shows) and let it settle. */
export async function openNewLook(page: Page, path: string): Promise<void> {
  await openLook(page, path, 'new')
}

export async function openLook(page: Page, path: string, look: 'new' | 'classic'): Promise<void> {
  await page.addInitScript((l) => localStorage.setItem('tm-look', l), look)
  await page.goto(path)
  await page.waitForLoadState('networkidle')
  await page.waitForTimeout(400)
}
