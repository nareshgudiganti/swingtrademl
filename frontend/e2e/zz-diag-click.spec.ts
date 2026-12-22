// TEMPORARY DIAGNOSTIC (removed before merge). Copy of the #227 setup.
// #227 / #281 acceptance: the Discover screen (/trademind/opportunities, new look) in a real browser against the fake
// backend (e2e/support/mockApi.ts). Nothing here reaches production or the live stack.
//
// The run served here is e2e/fixtures/discover-run.json (7 ideas, all four words) and the sector map is
// e2e/fixtures/discover-sectors.json. Both are NEW fixture files; the shared fixtures are untouched.
import type { Page } from '@playwright/test'

import discoverRun from './fixtures/discover-run.json' with { type: 'json' }
import discoverSectors from './fixtures/discover-sectors.json' with { type: 'json' }
import { mockApi, type Role } from './support/mockApi'
import { expect, test } from './support/test'

const json = (body: unknown, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) })


type Opts = {
  role?: Role
  run?: unknown
  /** The sector map: a map, or 'refused' (an account that may not read it). */
  sectors?: Record<string, string | null> | 'refused'
  health?: unknown
  rules?: unknown
}

/** Fake backend + new look, with the Discover run, the sector map and (optionally) other answers on top. */
async function setup(page: Page, o: Opts = {}) {
  await mockApi(page, { role: o.role ?? 'owner' })
  await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
  // Registered after mockApi, so these win.
  await page.route(
    (u) => u.pathname === '/api/v1/brain/runs/latest',
    (r) => r.fulfill(json(o.run ?? discoverRun)),
  )
  // Discover reads each stock's STORED sector (and rank) from the stock-intelligence collection. Built from the same
  // sector fixture: a stock with no sector entry is served as "no_sector".
  await page.route(
    (u) => u.pathname === '/api/v1/ml/stock-intelligence',
    (r) => {
      // Only Discover's own sector read (it names its stocks). The "Model readings by horizon" panel asks for the whole
      // list without symbols: it keeps the answer it had before.
      const symbols = new URL(r.request().url()).searchParams.getAll('symbol')
      if (symbols.length === 0) return r.fallback()
      if (o.sectors === 'refused') return r.fulfill(json({ detail: 'Not in your plan.' }, 403))
      const map: Record<string, string | null> = o.sectors ?? discoverSectors
      const stocks = symbols.map((symbol, i) => {
        const name = map[symbol] ?? null
        return {
          identity: { security_id: 9000 + i, symbol, current_symbol: symbol, name: null, status: 'ok' },
          context: { state: 'fresh', latest_bar_date: null, latest_close: null, latest_closed_session: null },
          sector: name
            ? { status: 'ranked', sector: `NIFTY ${name.toUpperCase()}`, name, rank: 1 + (i % 5), of_total: 15, rotation: null, in_top_sectors: true }
            : { status: 'no_sector', sector: null, name: null, rank: null, of_total: null, rotation: null, in_top_sectors: null },
          horizons: {},
        }
      })
      return r.fulfill(json({
        as_of: '2026-12-09', filters: { horizons: [5], session: null, state: null }, total: stocks.length, limit: 200, offset: 0,
        next_offset: null, universe_capped: false, unresolved_symbols: [], stocks, limitations: [], audience: 'member',
      }))
    },
  )
  if (o.health) await page.route((u) => u.pathname === '/api/v1/brain/health', (r) => r.fulfill(json(o.health)))
  if (o.rules) await page.route((u) => u.pathname === '/api/v1/config/trading-rules', (r) => r.fulfill(json(o.rules)))
}


async function openDiscover(page: Page) {
  await page.goto('/trademind/opportunities')
  await expect(page.locator('[data-page="discover-new"]')).toBeVisible()
}

test('DIAG where is the AI analysis link and what covers it', async ({ page }) => {
  await setup(page)
  await openDiscover(page)
  const row = page.getByTestId('discover-table').locator('tbody tr').filter({ has: page.getByText('INFY', { exact: true }) })
  const link = row.getByRole('link', { name: /AI analysis/ })
  await link.waitFor()
  for (const wait of [0, 1500]) {
    if (wait) await page.waitForTimeout(wait)
    const info = await link.evaluate((el) => {
      const r = (e: Element) => {
        const b = e.getBoundingClientRect()
        return [Math.round(b.left), Math.round(b.top), Math.round(b.width), Math.round(b.height)]
      }
      const chain: unknown[] = []
      for (let e: Element | null = el; e && e !== document.documentElement; e = e.parentElement) {
        const s = getComputedStyle(e)
        chain.push({ t: e.tagName.toLowerCase() + '.' + String(e.className).slice(0, 40), rect: r(e), ov: s.overflowX + '/' + s.overflowY, pos: s.position, z: s.zIndex, pe: s.pointerEvents, clip: s.clipPath, cont: s.contain, tr: s.transform, sw: (e as HTMLElement).scrollWidth, cw: (e as HTMLElement).clientWidth })
      }
      const b = el.getBoundingClientRect()
      const cx = b.left + b.width / 2
      const cy = b.top + b.height / 2
      const hit = document.elementFromPoint(cx, cy)
      const hits = document.elementsFromPoint(cx, cy).slice(0, 5).map((e) => e.tagName.toLowerCase() + '.' + String(e.className).slice(0, 40))
      return { vw: innerWidth, vh: innerHeight, sx: scrollX, sy: scrollY, font: getComputedStyle(el).fontFamily, fontsLoaded: [...document.fonts].map((f) => f.family + ':' + f.status), hit: hit && hit.tagName.toLowerCase() + '.' + String(hit.className).slice(0, 40), hits, chain }
    })
    console.log('DIAG wait=' + wait + ' ' + JSON.stringify(info))
  }
  await link.click({ timeout: 5000 }).catch((e) => console.log('DIAG click failed: ' + String(e).slice(0, 600).split(String.fromCharCode(10)).join(' | ')))
})
