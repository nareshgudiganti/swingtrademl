// V2-M06-T03: moving between the owner's research pages, in a real browser and in both looks: one current tab, the
// keyboard walks the tabs in order with focus you can see, the pages link to each other, a phone does not scroll
// sideways, and members and testers get no entry and are sent away. Fake backend, empty demo records.
//
// That the server itself refuses everyone but the owner is covered by the backend's Observatory tests.
import type { Page } from '@playwright/test'

import { mockApi, type Role } from './support/mockApi'
import { expectFits, PHONE_USE } from './support/phoneFit'
import { expect, test } from './support/test'

const json = (body: unknown) => ({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })

// In the order the tabs are shown. `ready` is the testid each page draws.
const PAGES = [
  { label: 'Observatory', path: '/trademind/observatory', ready: 'obs-page' },
  { label: 'Paper Observatory', path: '/trademind/paper-observatory', ready: null },
  { label: 'Evidence index', path: '/trademind/evidence-index', ready: 'evidence-index' },
  { label: 'Research journal', path: '/trademind/research-journal', ready: 'research-journal' },
  { label: 'Past test runs', path: '/trademind/evidence-index/runs', ready: 'validation-runs' },
] as const

const RECORDS: Record<string, unknown> = {
  'evidence-index': { sections: [], limits: [] },
  'research-journal': { state: 'not_recorded', note: 'Demo: nothing recorded.', entries: [], counts: { observation: 0, limitation: 0, invalid: 0 }, limits: [] },
  'validation-runs': { runs: [], counts: { runs: 0, unreadable: 0, withheld: 0, commit_not_found: 0, limits_not_found: 0, quote_problems: 0 }, limits: [] },
}

async function setup(page: Page, look: 'new' | 'classic', role: Role = 'owner') {
  await mockApi(page, { role })
  for (const [name, body] of Object.entries(RECORDS)) {
    await page.route((u) => u.pathname === `/api/v1/brain/observatory/${name}`, (r) => r.fulfill(json(body)))
  }
  await page.addInitScript((l) => localStorage.setItem('tm-look', l), look)
}

const subnav = (page: Page) => page.getByTestId('subnav')
const tab = (page: Page, label: string) => subnav(page).getByRole('link', { name: label, exact: true })

/** This tab, and only this one, is marked as the current page anywhere in the app. */
async function expectOnlyCurrent(page: Page, label: string) {
  await expect(tab(page, label)).toHaveAttribute('aria-current', 'page')
  await expect(tab(page, label)).toHaveClass(/active/)
  await expect(page.locator('[aria-current="page"]')).toHaveCount(1)
  await expect(subnav(page).locator('a.active')).toHaveCount(1)
}

/** The focused link shows it: an outline, a ring or a changed background compared with an unfocused neighbour. */
const looks = (page: Page, label: string) =>
  tab(page, label).evaluate((el) => {
    const s = getComputedStyle(el)
    return { outline: s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0, keyboard: el.matches(':focus-visible') }
  })

for (const look of ['classic', 'new'] as const) {
  test.describe(`research navigation, ${look} look`, () => {
    test('owner: the keyboard walks the tabs in order, sees where it is, and each page has one current tab', async ({ page }) => {
      await setup(page, look)
      await page.goto(PAGES[0].path)
      await expectOnlyCurrent(page, PAGES[0].label)
      await tab(page, PAGES[0].label).focus()
      for (const next of PAGES.slice(1)) {
        await page.keyboard.press('Tab')
        await expect(tab(page, next.label)).toBeFocused()
        expect(await looks(page, next.label), `${next.label} focus`).toEqual({ outline: true, keyboard: true })
        await page.keyboard.press('Enter')
        await expect(page).toHaveURL(new RegExp(`${next.path}$`))
        if (next.ready) await expect(page.getByTestId(next.ready)).toBeVisible()
        await expectOnlyCurrent(page, next.label)
      }
    })

    test('owner: the research pages link to each other in plain words', async ({ page }) => {
      await setup(page, look)
      await page.goto('/trademind/evidence-index')
      await page.getByRole('link', { name: /^Research journal: limits of our data/ }).click()
      await expectOnlyCurrent(page, 'Research journal')
      await page.getByRole('link', { name: /^Evidence index: what the research/ }).click()
      await expectOnlyCurrent(page, 'Evidence index')
      await page.getByTestId('evidence-runs-link').click()
      await expectOnlyCurrent(page, 'Past test runs')
    })

    test.describe('on a phone', () => {
      test.use(PHONE_USE)

      test('owner: every research page fits and keeps one current tab', async ({ page }) => {
        await setup(page, look)
        for (const p of PAGES) {
          await page.goto(p.path)
          if (p.ready) await expect(page.getByTestId(p.ready)).toBeVisible()
          await expectOnlyCurrent(page, p.label)
          await expectFits(page, p.label)
        }
        // In the new look the tabs sit at the far end of the menu row: a tap still reaches them.
        await page.goto('/trademind/evidence-index')
        await tab(page, 'Past test runs').scrollIntoViewIfNeeded()
        await expect(tab(page, 'Past test runs')).toBeInViewport({ ratio: 0.99 }) // not 1: part of a pixel is lost to rounding
        await tab(page, 'Past test runs').tap()
        await expectOnlyCurrent(page, 'Past test runs')
      })
    })

    for (const role of ['member', 'tester'] as const) {
      test(`${role}: no research entry, and every address goes to Today`, async ({ page }) => {
        await setup(page, look, role)
        for (const p of PAGES) {
          await page.goto(p.path)
          await expect(page).toHaveURL(/\/trademind$/)
          await expect(page.getByTestId('nav-today')).toBeVisible()
          for (const q of PAGES) await expect(page.locator(`a[href="${q.path}"]`)).toHaveCount(0)
        }
      })
    }
  })
}
