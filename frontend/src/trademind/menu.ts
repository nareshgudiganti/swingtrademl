// The TradeMind menu: five sections (owner-approved 2026-10-16), the pages in each, and which of them only
// the owner may open. Pure data and functions, so it can be tested; TradeMindApp.tsx renders from it.
// The route table in TradeMindApp.tsx is separate and unchanged: this only decides where a page appears
// in the menu and which section is highlighted.

// realAccount: shown only to the account allowed to see the real Zerodha account (REAL_ACCOUNT_USERS).
// manualTest: shown only to accounts allowed to make manual practice buys: the owner or a tester (tr3).
export type Page = {
  to: string
  label: string
  end?: boolean
  ownerOnly?: boolean
  needsTesting?: boolean
  realAccount?: boolean
  manualTest?: boolean
}
export type SectionId = 'today' | 'discover' | 'portfolio' | 'insights' | 'admin'
export type Section = { id: SectionId; label: string; pages: Page[]; also?: string[]; ownerOnly?: boolean }

export type AdminGroupId = 'overview' | 'observatory' | 'models' | 'safety' | 'system' | 'settings'
export type AdminGroup = {
  id: AdminGroupId
  label: string
  pages: Page[]
  /** A sub-heading shown in the tab row before the page at this address. */
  heading?: { before: string; text: string }
}

/** Admin's six entries (owner-approved 2026-12-05). Pages are existing screens; selecting an entry opens its first. */
export const ADMIN_GROUPS: AdminGroup[] = [
  { id: 'overview', label: 'Overview', pages: [{ to: '/trademind/admin', label: 'Status' }] },
  {
    id: 'observatory',
    label: 'Observatory',
    pages: [
      { to: '/trademind/observatory', label: 'Brain decisions' },
      { to: '/trademind/paper-observatory', label: 'Paper observation' },
    ],
  },
  {
    id: 'models',
    label: 'Models & Research',
    pages: [
      { to: '/trademind/model-registry', label: 'Catalogue' },
      { to: '/trademind/horizon-picks', label: 'Horizon picks' },
    ],
  },
  {
    id: 'safety',
    label: 'Safety & Risk',
    pages: [
      { to: '/trademind/control', label: 'Control' },
      { to: '/trademind/risk', label: 'Risk' },
      { to: '/trademind/golive', label: 'Go-live' },
    ],
  },
  {
    id: 'system',
    label: 'System & Data',
    pages: [
      { to: '/trademind/system', label: 'System' },
      { to: '/trademind/jobs', label: 'Jobs' },
    ],
  },
  {
    id: 'settings',
    label: 'Settings',
    heading: { before: '/trademind/people', text: 'User Management' },
    pages: [
      { to: '/trademind/setup', label: 'Setup' },
      { to: '/trademind/alerts', label: 'Alerts' },
      // The old Settings screen (password, sign out everywhere, system, watchlist). It lives outside TradeMind (App.tsx).
      { to: '/settings', label: 'General Setup' },
      // The admin console: people, Free/Pro, gifts, change log. Asks for a two-step code; the server enforces it.
      { to: '/trademind/people', label: 'People' },
      { to: '/trademind/invites', label: 'Invites' },
      { to: '/trademind/plans', label: 'Plans' },
    ],
  },
]

/** One link per Admin entry: its name, pointing at its first page. */
export const ADMIN_ENTRIES: Page[] = ADMIN_GROUPS.map((g) => ({ to: g.pages[0]!.to, label: g.label }))

export function adminGroupFor(path: string): AdminGroup | undefined {
  return ADMIN_GROUPS.find((g) => g.pages.some((p) => matches(path, p.to)))
}

export const SECTIONS: Section[] = [
  {
    id: 'today',
    label: 'Today',
    // One page, so no row of tabs under the bar. oa5 folded Swing Picks into Today; its old tab is gone, but
    // /trademind/dashboard still opens Today at the full pick list (the route is in TradeMindApp.tsx).
    pages: [{ to: '/trademind', label: 'Today', end: true }],
    also: ['/trademind/dashboard', '/trademind/account'],
  },
  {
    id: 'discover',
    label: 'Discover',
    pages: [
      { to: '/trademind/opportunities', label: 'Opportunities' },
      { to: '/trademind/watchlist', label: 'Watchlist', ownerOnly: true },
      { to: '/trademind/market', label: 'Market' },
      { to: '/trademind/ai', label: 'Why (AI)' },
    ],
    also: ['/trademind/stock', '/trademind/compare'],
  },
  {
    id: 'portfolio',
    label: 'Portfolio',
    pages: [
      { to: '/trademind/positions', label: 'Bot (Paper)' },
      { to: '/trademind/testing', label: 'Testing (Paper)', ownerOnly: true, needsTesting: true },
      { to: '/trademind/manual-test', label: 'Manual test (Paper)', needsTesting: true, manualTest: true },
      { to: '/trademind/holdings', label: 'My Zerodha (Real)', ownerOnly: true, realAccount: true },
      { to: '/trademind/portfolio', label: 'Paper Overview' },
    ],
    also: ['/trademind/overview'],
  },
  {
    id: 'insights',
    label: 'Insights',
    pages: [
      { to: '/trademind/records', label: 'Records' },
      { to: '/trademind/learn', label: 'Learn' },
    ],
  },
  {
    id: 'admin',
    label: 'Admin',
    ownerOnly: true,
    // Six entries (ADMIN_GROUPS above); this is every page in them, in order.
    pages: ADMIN_GROUPS.flatMap((g) => g.pages),
  },
]

export const ADMIN_SECTION: Section = SECTIONS.find((s) => s.id === 'admin')!

export function matches(path: string, to: string, end?: boolean): boolean {
  return end ? path === to || path === `${to}/` : path === to || path.startsWith(`${to}/`)
}

/** The section a path belongs to, or undefined when no section lists it. */
export function findSection(path: string): Section | undefined {
  return SECTIONS.find(
    (s) => s.pages.some((p) => matches(path, p.to, p.end)) || s.also?.some((a) => matches(path, a)),
  )
}

/** The section to highlight. A non-owner never lands in an owner-only section: they get Today. */
export function resolveSection(path: string, owner: boolean): Section {
  const found = findSection(path)
  if (!found || (found.ownerOnly && !owner)) return SECTIONS[0]!
  return found
}

export function visibleSections(owner: boolean): Section[] {
  return SECTIONS.filter((s) => owner || !s.ownerOnly)
}

/**
 * The pages this viewer sees in the menu. `testingOn: false` (paper testing switched off on the server) hides the
 * Testing tab from the menu only; its URL is still routed and still shows its own "switched off" card.
 * `realAccount: false` (this account is not in REAL_ACCOUNT_USERS) hides the real Zerodha tab, even for an owner.
 * `manualTest` (default: the owner) shows the Manual test tab; pass true for a tester. A plain member never gets it.
 */
export function visiblePages(
  section: Section,
  owner: boolean,
  opts: { testingOn?: boolean; realAccount?: boolean; manualTest?: boolean } = {},
): Page[] {
  const testingOn = opts.testingOn ?? true
  const realAccount = opts.realAccount ?? true
  const manualTest = opts.manualTest ?? owner
  return section.pages.filter(
    (p) =>
      (owner || !p.ownerOnly) &&
      (testingOn || !p.needsTesting) &&
      (realAccount || !p.realAccount) &&
      (manualTest || !p.manualTest),
  )
}

/** "My Zerodha (Real)" -> the text and its Paper/Real tag, so the tag can be styled and kept visible on a phone. */
export function splitLabel(label: string): { text: string; tag: 'Paper' | 'Real' | undefined } {
  const m = /^(.*?)\s*\((Paper|Real)\)$/.exec(label)
  return m ? { text: m[1]!, tag: m[2] as 'Paper' | 'Real' } : { text: label, tag: undefined }
}
