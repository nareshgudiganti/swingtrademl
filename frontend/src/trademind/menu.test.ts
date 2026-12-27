import { describe, expect, it } from 'vitest'

import appSource from './TradeMindApp.tsx?raw'
import stockSource from './pages/StockDetail.tsx?raw'
import { ADMIN_SECTION, SECTIONS, findSection, matches, resolveSection, splitLabel, visiblePages, visibleSections } from './menu'
import { activeNav, navPages, visibleNav } from './newMenu'

// Every TradeMind path that existed before the redesign, and the section it now belongs to.
const EXPECTED: Record<string, string> = {
  '/trademind': 'today',
  '/trademind/dashboard': 'today',
  '/trademind/opportunities': 'discover',
  '/trademind/watchlist': 'discover',
  '/trademind/market': 'discover',
  '/trademind/ai': 'discover',
  '/trademind/positions': 'portfolio',
  '/trademind/testing': 'portfolio',
  '/trademind/holdings': 'portfolio',
  '/trademind/portfolio': 'portfolio',
  '/trademind/records': 'insights',
  '/trademind/learn': 'insights',
  '/trademind/control': 'admin',
  '/trademind/golive': 'admin',
  '/trademind/risk': 'admin',
  '/trademind/system': 'admin',
  '/trademind/setup': 'admin',
  '/trademind/observatory': 'admin',
  '/trademind/jobs': 'admin',
  '/trademind/alerts': 'admin',
  '/trademind/plans': 'admin',
  '/trademind/people': 'admin',
  '/trademind/invites': 'admin',
}
const PARAM_ROUTES: Record<string, string> = {
  '/trademind/stock/INFY': 'discover',
  '/trademind/positions/INFY': 'portfolio',
  '/trademind/ai/INFY': 'discover',
}

describe('the five sections', () => {
  it('are Today, Discover, Portfolio, Insights, Admin, in that order', () => {
    expect(SECTIONS.map((s) => s.label)).toEqual(['Today', 'Discover', 'Portfolio', 'Insights', 'Admin'])
    expect(SECTIONS.map((s) => s.id)).toEqual(['today', 'discover', 'portfolio', 'insights', 'admin'])
  })

  it('show five to the owner and four (no Admin) to anyone else', () => {
    expect(visibleSections(true).map((s) => s.id)).toEqual(['today', 'discover', 'portfolio', 'insights', 'admin'])
    expect(visibleSections(false).map((s) => s.id)).toEqual(['today', 'discover', 'portfolio', 'insights'])
  })

  it('list no page twice', () => {
    const all = SECTIONS.flatMap((s) => s.pages.map((p) => p.to))
    expect(new Set(all).size).toBe(all.length)
    expect(all.every((to) => to.startsWith('/trademind'))).toBe(true)
  })

  it('make Admin the only owner-only section, holding the same pages the avatar menu lists', () => {
    expect(SECTIONS.filter((s) => s.ownerOnly).map((s) => s.id)).toEqual(['admin'])
    expect(ADMIN_SECTION.id).toBe('admin')
  })
})

describe('where every existing page lives', () => {
  it.each(Object.entries(EXPECTED))('%s is in %s', (path, id) => {
    expect(findSection(path)?.id).toBe(id)
    expect(resolveSection(path, true).id).toBe(id)
  })

  it.each(Object.entries(PARAM_ROUTES))('parameter routes resolve to their section: %s', (path, id) => {
    expect(findSection(path)?.id).toBe(id)
  })

  it('does not treat a longer path as a prefix of "/trademind" itself', () => {
    expect(findSection('/trademind/dashboard')?.id).toBe('today')
    expect(findSection('/trademind/nothing-here')).toBeUndefined()
  })

  it('every route in TradeMindApp.tsx belongs to a section', () => {
    const routes = [...appSource.matchAll(/<Route\s+path="([^"]+)"/g)].map((m) => m[1]!)
    const concrete = routes
      .filter((r) => r !== '/trademind' && r !== '*')
      .map((r) => `/trademind/${r.replace(/:[A-Za-z]+/g, 'X')}`)
    concrete.push('/trademind')
    expect(concrete.length).toBeGreaterThan(15) // the route table was actually read
    // New look only (owner): the classic menu has no Shadow Test; in the classic look the route goes back to Today.
    const newLookOnly = ['/trademind/shadow-test', '/trademind/groww-tracker']
    const orphans = concrete.filter((p) => findSection(p) === undefined && !newLookOnly.includes(p))
    expect(orphans).toEqual([])
  })
})

describe('what a non-owner can see', () => {
  const ownerOnlyPaths = ['/trademind/watchlist', '/trademind/testing', '/trademind/holdings', ...SECTIONS.filter((s) => s.ownerOnly).flatMap((s) => s.pages.map((p) => p.to))]

  it('never includes an owner-only section or page', () => {
    for (const sec of visibleSections(false)) {
      expect(sec.ownerOnly).toBeFalsy()
      for (const page of visiblePages(sec, false)) expect(ownerOnlyPaths).not.toContain(page.to)
    }
  })

  it('a non-owner on an admin path resolves to Today, never to the hidden Admin section', () => {
    for (const p of ['/trademind/control', '/trademind/golive', '/trademind/observatory']) {
      expect(resolveSection(p, false).id).toBe('today')
    }
  })

  it("a section's link is its first page visible to this viewer", () => {
    for (const owner of [true, false]) {
      for (const sec of visibleSections(owner)) {
        const first = visiblePages(sec, owner)[0]
        expect(first, `${sec.id} has a visible page for owner=${owner}`).toBeDefined()
        expect(first!.ownerOnly && !owner).toBeFalsy()
      }
    }
  })

  it('keeps the pages a non-owner could open before the redesign', () => {
    const shown = new Set(visibleSections(false).flatMap((s) => visiblePages(s, false).map((p) => p.to)))
    for (const p of ['/trademind', '/trademind/opportunities', '/trademind/market', '/trademind/ai', '/trademind/positions', '/trademind/portfolio', '/trademind/records', '/trademind/learn']) {
      expect(shown.has(p), p).toBe(true)
    }
    // The old Swing Picks address is no longer a tab, but still opens (Today at the pick list) for everyone.
    expect(resolveSection('/trademind/dashboard', false).id).toBe('today')
  })
})

describe('Today is one page (the Swing Picks tab is gone)', () => {
  const today = SECTIONS.find((s) => s.id === 'today')!

  it('lists only Today, so no row of tabs shows under the bar', () => {
    for (const owner of [true, false]) expect(visiblePages(today, owner).map((p) => p.to)).toEqual(['/trademind'])
    expect(SECTIONS.flatMap((s) => s.pages.map((p) => p.label))).not.toContain('Swing Picks')
  })

  it('/trademind/dashboard still belongs to Today and is still routed', () => {
    expect(findSection('/trademind/dashboard')?.id).toBe('today')
    expect(findSection('/trademind/dashboard/')?.id).toBe('today')
    expect(appSource).toContain('path="dashboard" element={<Today ')
  })
})

describe('owner-only pages are guarded by their route, not only hidden from the menu', () => {
  // The text of each <Route path="..."> element, up to the next <Route path=.
  const blocks = new Map<string, string>()
  const parts = appSource.split(/<Route\s+path="/).slice(1)
  for (const part of parts) blocks.set(part.slice(0, part.indexOf('"')), part)

  const ownerPaths = [...SECTIONS.flatMap((s) => s.pages.map((p) => ({ section: s, page: p })))]
    .filter(({ section, page }) => section.ownerOnly || page.ownerOnly)
    .map(({ page }) => page.to)

  it('read the route table', () => {
    expect(ownerPaths.length).toBeGreaterThanOrEqual(9)
    expect(blocks.size).toBeGreaterThan(15)
  })

  it.each(ownerPaths)('%s redirects a non-owner away', (to) => {
    const key = to.replace('/trademind/', '')
    const block = blocks.get(key)
    expect(block, `no <Route path="${key}"> in TradeMindApp.tsx`).toBeDefined()
    expect(block).toMatch(/ownerConsole/)
    expect(block).toMatch(/<Navigate /)
  })
})

describe('Phase 2: the four Portfolio tabs', () => {
  const portfolio = SECTIONS.find((s) => s.id === 'portfolio')!

  it('use the approved names, in order, on the same URLs', () => {
    expect(portfolio.pages.map((p) => [p.to, p.label])).toEqual([
      ['/trademind/positions', 'Bot (Paper)'],
      ['/trademind/testing', 'Testing (Paper)'],
      ['/trademind/manual-test', 'Manual test (Paper)'],
      ['/trademind/holdings', 'My Zerodha (Real)'],
      ['/trademind/portfolio', 'Paper Overview'],
    ])
  })

  it('keep Testing and My Zerodha owner-only', () => {
    expect(visiblePages(portfolio, false).map((p) => p.to)).toEqual(['/trademind/positions', '/trademind/portfolio'])
  })

  it('show Manual test to the owner and a tester only, never a plain member (tr3)', () => {
    expect(visiblePages(portfolio, true).map((p) => p.to)).toContain('/trademind/manual-test')
    expect(visiblePages(portfolio, false, { manualTest: true }).map((p) => p.to)).toContain('/trademind/manual-test')
    expect(visiblePages(portfolio, false).map((p) => p.to)).not.toContain('/trademind/manual-test')
    expect(visiblePages(portfolio, true, { testingOn: false }).map((p) => p.to)).not.toContain('/trademind/manual-test')
    expect(appSource).toMatch(/path="manual-test"\s+element=\{<ManualTestRoute/)
  })

  it('hide My Zerodha (Real) from an owner who is not the real-account user', () => {
    expect(visiblePages(portfolio, true, { realAccount: false }).map((p) => p.to)).not.toContain('/trademind/holdings')
    expect(visiblePages(portfolio, true, { realAccount: true }).map((p) => p.to)).toContain('/trademind/holdings')
    expect(visiblePages(portfolio, false, { realAccount: true }).map((p) => p.to)).not.toContain('/trademind/holdings')
  })

  it('hide Testing from the menu when paper testing is off, and only then', () => {
    expect(visiblePages(portfolio, true, { testingOn: false }).map((p) => p.to)).not.toContain('/trademind/testing')
    expect(visiblePages(portfolio, true, { testingOn: true }).map((p) => p.to)).toContain('/trademind/testing')
    expect(visiblePages(portfolio, true).map((p) => p.to)).toContain('/trademind/testing')
  })

  it('still files /trademind/testing under Portfolio when it is hidden (the direct URL keeps working)', () => {
    expect(findSection('/trademind/testing')?.id).toBe('portfolio')
    expect(resolveSection('/trademind/testing', true).id).toBe('portfolio')
  })

  it('splits a tab name into its text and its Paper/Real tag', () => {
    expect(splitLabel('My Zerodha (Real)')).toEqual({ text: 'My Zerodha', tag: 'Real' })
    expect(splitLabel('Bot (Paper)')).toEqual({ text: 'Bot', tag: 'Paper' })
    expect(splitLabel('Paper Overview')).toEqual({ text: 'Paper Overview', tag: undefined })
  })
})

describe('oa3: Plans is an Admin page', () => {
  it('sits in Admin, last, under the name "Plans"', () => {
    expect(ADMIN_SECTION.pages.at(-1)).toEqual({ to: '/trademind/plans', label: 'Plans' })
  })

  it('is hidden from a non-owner (Admin is owner only)', () => {
    const shown = visibleSections(false).flatMap((s) => visiblePages(s, false).map((p) => p.to))
    expect(shown).not.toContain('/trademind/plans')
  })

  it('mounts the existing Plans manager, unchanged, behind the owner check', () => {
    expect(appSource).toMatch(/const PlansManager = lazyPage\(\(\) => import\('\.\.\/pages\/PlansManager'\)\)/)
    expect(appSource).toMatch(/<Route path="plans" element=\{ownerConsole \? <div className="tm-page"><PlansManager \/><\/div> : <Navigate /)
  })
})

describe('oa7: the old "Brain Logs" section is broken up', () => {
  // What Brain Logs held before the redesign, and where each page lives now.
  const MOVED: [string, string, string][] = [
    ['Decisions', '/trademind', 'today'],
    ['AI', '/trademind/ai', 'discover'],
    ['Observatory', '/trademind/observatory', 'admin'],
  ]

  it('there is no "Brain Logs" section, and no section or page uses the name', () => {
    expect(SECTIONS.map((s) => s.label)).not.toContain('Brain Logs')
    expect(SECTIONS.flatMap((s) => s.pages.map((p) => p.label))).not.toContain('Brain Logs')
    expect(appSource).not.toMatch(/Brain Logs/)
  })

  it.each(MOVED)('%s (%s) is still in the menu, now under %s', (_name, to, id) => {
    const sec = SECTIONS.find((s) => s.id === id)!
    expect(sec.pages.map((p) => p.to)).toContain(to)
    expect(findSection(to)?.id).toBe(id)
  })

  it('AI sits with the stock page it explains, and the stock page links to it', () => {
    expect(findSection('/trademind/stock/INFY')?.id).toBe(findSection('/trademind/ai')?.id)
    expect(findSection('/trademind/ai/INFY')?.id).toBe('discover')
    expect(stockSource).toMatch(/to=\{`\/trademind\/ai\/\$\{encodeURIComponent\(symbol\)\}`\}/)
  })

  it('every old URL is still routed', () => {
    // oa5: the index is Today (the old Home + Swing Picks), and /trademind/dashboard opens it at the pick list.
    for (const r of ['index element={<Today ', 'path="dashboard" element={<Today ', 'path="ai" element', 'path="ai/:symbol" element', 'path="observatory" element']) {
      expect(appSource).toContain(r)
    }
  })
})

describe('the admin console is an Admin page for the owner only', () => {
  it('sits in Admin under the name "People"', () => {
    expect(ADMIN_SECTION.pages).toContainEqual({ to: '/trademind/people', label: 'People' })
  })

  it('is hidden from a non-owner', () => {
    const shown = visibleSections(false).flatMap((s) => visiblePages(s, false).map((p) => p.to))
    expect(shown).not.toContain('/trademind/people')
  })

  it('is behind the owner check on direct navigation (a non-owner is sent back to Today)', () => {
    expect(appSource).toMatch(/<Route path="people" element=\{ownerConsole \? <div className="tm-page"><AdminUsers \/><\/div> : <Navigate to="\/trademind" replace \/>\} \/>/)
  })
})

describe('V2-M06-T03: the research pages in both menus', () => {
  const RUNS = '/trademind/evidence-index/runs'
  const RESEARCH = [
    '/trademind/observatory',
    '/trademind/paper-observatory',
    '/trademind/evidence-index',
    '/trademind/research-journal',
    RUNS,
  ]
  /** The tabs that would be marked as the current page, by the same rule the menus render with. */
  const current = (pages: { to: string; end?: boolean }[], path: string) =>
    pages.filter((p) => matches(path, p.to, p.end)).map((p) => p.to)

  it.each(RESEARCH)('classic: %s is the one current tab for the owner', (path) => {
    for (const at of [path, `${path}/`]) {
      const section = resolveSection(at, true)
      expect(section.id).toBe('admin')
      expect(current(visiblePages(section, true), at)).toEqual([path])
    }
  })

  it.each(RESEARCH)('new look: %s is the one current tab for the owner, under Evidence', (path) => {
    for (const at of [path, `${path}/`]) {
      const item = activeNav(at, true)
      expect(item.id).toBe('evidence')
      expect(current(navPages(item, true), at)).toEqual([path])
    }
  })

  it('names Past test runs the same in both menus', () => {
    const labels = [ADMIN_SECTION.pages, visibleNav(true).find((n) => n.id === 'evidence')!.pages].map(
      (pages) => pages.find((p) => p.to === RUNS)?.label,
    )
    expect(labels).toEqual(['Past test runs', 'Past test runs'])
  })

  it('shows a member none of them, in either menu', () => {
    const classic = visibleSections(false).flatMap((s) => visiblePages(s, false).map((p) => p.to))
    const newLook = visibleNav(false).flatMap((n) => navPages(n, false).map((p) => p.to))
    for (const to of RESEARCH) {
      expect(classic).not.toContain(to)
      expect(newLook).not.toContain(to)
    }
  })
})
