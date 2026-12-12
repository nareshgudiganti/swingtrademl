// Route-guard inventory (#952, supports #227 and #296). Every route that App.tsx serves carries an explicit label:
//   owner  - the real owner only
//   member - any signed-in account (a plan may still limit it; the API enforces the same limit)
//   public - works signed out
// The test reads App.tsx itself, so a new route with no label fails here, and a label whose route is gone fails too.
// Owner routes are then rendered for a member to prove the member does not get the page.
// Test only: it changes no app behaviour.
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from './App'
import { deletionLinkKind } from './lib/deletionRules'

// App.tsx reads the address and the sign-in token when it loads, and these tests run in plain Node.
vi.hoisted(() => {
  const store = new Map<string, string>([['stml.token', 'test-token']])
  const g = globalThis as Record<string, unknown>
  g.localStorage = {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, v),
    removeItem: (k: string) => void store.delete(k),
    clear: () => store.clear(),
  }
  g.window = { location: { href: 'http://localhost/', pathname: '/', search: '', assign: () => {}, replace: () => {} } }
})

// Each screen becomes a marker, so the output says which page was drawn. No page code or API call runs.
vi.mock('./pages/Dashboard', () => ({ default: () => <div data-page="Dashboard" /> }))
vi.mock('./pages/Finance', () => ({ default: () => <div data-page="Finance" /> }))
vi.mock('./pages/Positions', () => ({ default: () => <div data-page="Positions" /> }))
vi.mock('./pages/Reports', () => ({ default: () => <div data-page="Reports" /> }))
vi.mock('./pages/ScanResults', () => ({ default: () => <div data-page="ScanResults" /> }))
vi.mock('./pages/Strategies', () => ({ default: () => <div data-page="Strategies" /> }))
vi.mock('./pages/Models', () => ({ default: () => <div data-page="Models" /> }))
vi.mock('./pages/Holdings', () => ({ default: () => <div data-page="Holdings" /> }))
vi.mock('./pages/Safety', () => ({ default: () => <div data-page="Safety" /> }))
vi.mock('./pages/Capital', () => ({ default: () => <div data-page="Capital" /> }))
vi.mock('./pages/ModelLab', () => ({ default: () => <div data-page="ModelLab" /> }))
vi.mock('./pages/PlanHome', () => ({ default: () => <div data-page="PlanHome" /> }))
vi.mock('./pages/AdminUsers', () => ({ default: () => <div data-page="AdminUsers" /> }))
vi.mock('./pages/HorizonPicks', () => ({ default: () => <div data-page="HorizonPicks" /> }))
vi.mock('./pages/ModelRegistry', () => ({ default: () => <div data-page="ModelRegistry" /> }))
vi.mock('./pages/PlansManager', () => ({ default: () => <div data-page="PlansManager" /> }))
vi.mock('./pages/Settings', () => ({ default: () => <div data-page="Settings" /> }))
vi.mock('./pages/Brain', () => ({ default: () => <div data-page="Brain" /> }))
vi.mock('./trademind/TradeMindApp', () => ({ default: () => <div data-page="TradeMindApp" /> }))
vi.mock('./auth/PublicSite', () => ({ default: () => <div data-page="PublicSite" /> }))
vi.mock('./auth/DeletionLinks', () => ({ default: () => <div data-page="DeletionLink" /> }))
vi.mock('./trademind/TradingRulesGate', () => ({ default: ({ children }: { children: unknown }) => <>{children}</> }))

type Label = 'owner' | 'member' | 'public'

// The inventory. Keep one line per route App.tsx serves. Redirect-only routes carry the label of whoever can reach them.
// Labels follow the guard that App.tsx applies (see GUARD_NOTES for the three that lean on the page or the API).
const ROUTE_LABELS: Record<string, Label> = {
  // The screen table (SCREENS)
  '/home': 'member', // planHome: Free and Pro home
  '/dashboard': 'member',
  '/strategies': 'member',
  '/holdings': 'owner', // realAccount: named people only (the real Zerodha account)
  '/portfolio': 'member', // feature bot_portfolio
  '/capital': 'member',
  '/reports': 'member', // feature bot_performance
  '/scans': 'member', // feature track_record
  '/model-lab': 'member', // feature model_lab
  '/safety': 'member',
  '/plans': 'owner', // manage: real owner only
  '/admin': 'owner', // manage: real owner only
  '/models': 'member', // full-app accounts only (see GUARD_NOTES)
  '/finance': 'member', // full-app accounts only (see GUARD_NOTES)
  '/settings': 'member', // full-app accounts only (see GUARD_NOTES)
  // Routes drawn outside the screen table
  '/': 'member', // redirect to the account's home
  '/brain': 'member', // full-app accounts only; hidden when the brain is off (see GUARD_NOTES)
  '/horizon-picks': 'owner', // classic shell, no App-level check; the page and the API refuse others
  '/model-registry': 'owner', // the page and the API refuse others
  '/paper-testing': 'owner', // redirect to /trademind/testing, owner branch only
  '/trademind': 'member', // TradeMind shell; its own routes decide per page
  '/trademind/plans': 'owner', // owner Plans page inside TradeMind
  '/plans/': 'owner', // the /plans/... prefix
  '*': 'member', // anything else redirects home
  // Email links that work signed in or out
  '/confirm-deletion': 'public',
  '/cancel-deletion': 'public',
}

// Honest notes on guards that are looser than their label suggests. These are findings, not changes (see PR).
const GUARD_NOTES: Record<string, string> = {
  '/models': 'reachable by any account while plan limits are off (seesAll), though it is an admin screen',
  '/finance': 'same as /models',
  '/settings': 'same as /models',
  '/brain': 'reachable by URL by any seesAll account; only the owner gets the menu link',
  '/horizon-picks': 'App.tsx draws it for any signed-in account; the page has no owner check, only the API refuses',
  '/plans': 'drawn in the classic shell for any signed-in account; PlansManager checks the owner itself',
  '/model-registry': 'drawn for any signed-in account; ModelRegistry checks the owner itself',
}

const APP_SOURCE = readFileSync(join(__dirname, 'App.tsx'), 'utf8')

/** Every path App.tsx serves, read from its source: screen table entries, Route paths and pathname checks. */
function routesInApp(src: string): string[] {
  const found = new Set<string>()
  for (const m of src.matchAll(/^\s*(?:\{\s*)?to:\s*'(\/[^']*)'/gm)) found.add(m[1]!)
  for (const m of src.matchAll(/<Route\s[^>]*?path="([^"]+)"/g)) found.add(m[1]!)
  for (const m of src.matchAll(/(?:===|startsWith\()\s*'(\/[^']*)'/g)) found.add(m[1]!)
  for (const m of src.matchAll(/\bto: '(\/[a-z-]+)'/g)) found.add(m[1]!)
  // Prefix checks name a family of routes: /plans/... and /trademind/...
  return [...found].filter((p) => p !== '/trademind/' && p !== '/confirm-deletion' && p !== '/cancel-deletion')
}

/** The guard flags written on each screen-table entry, read from the source. */
function screenGuards(src: string): Record<string, { manage: boolean; realAccount: boolean }> {
  const start = src.indexOf('const SCREENS: Screen[] = [')
  const end = src.indexOf('\n]', start)
  const table = src.slice(start, end)
  const out: Record<string, { manage: boolean; realAccount: boolean }> = {}
  for (const entry of table.split(/\n  (?=\{)/)) {
    const to = /to:\s*'(\/[^']*)'/.exec(entry)?.[1]
    if (!to) continue
    out[to] = { manage: /manage:\s*true/.test(entry), realAccount: /realAccount:\s*true/.test(entry) }
  }
  return out
}

const SIGNED_OUT_ROUTES = ['/confirm-deletion', '/cancel-deletion']
const missingLabels = (src: string) => routesInApp(src).filter((p) => !(p in ROUTE_LABELS))
const staleLabels = (src: string) => {
  const present = new Set([...routesInApp(src), ...SIGNED_OUT_ROUTES])
  return Object.keys(ROUTE_LABELS).filter((p) => !present.has(p))
}

describe('route inventory', () => {
  const labelled = new Set(Object.keys(ROUTE_LABELS))

  it('every route in App.tsx has a label', () => {
    const missing = missingLabels(APP_SOURCE)
    expect(missing, `routes with no owner/member/public label: ${missing.join(', ')}`).toEqual([])
  })

  it('every labelled route still exists', () => {
    const stale = staleLabels(APP_SOURCE)
    expect(stale, `labelled routes that App.tsx no longer serves: ${stale.join(', ')}`).toEqual([])
  })

  // The red checks: the same two rules, run on an App.tsx that has been changed, must fail.
  it('red check: a new route with no label is caught (Route element)', () => {
    const changed = APP_SOURCE.replace('<Route path="*"', '<Route path="/fake-unlabelled" element={null} />\n<Route path="*"')
    expect(missingLabels(changed)).toEqual(['/fake-unlabelled'])
  })

  it('red check: a new screen-table entry with no label is caught', () => {
    const changed = APP_SOURCE.replace(
      "const SCREENS: Screen[] = [",
      "const SCREENS: Screen[] = [\n  { to: '/fake-screen', label: 'Fake', Icon: HomeIcon, element: null },",
    )
    expect(missingLabels(changed)).toEqual(['/fake-screen'])
  })

  it('red check: a route that is removed leaves a stale label that is caught', () => {
    const changed = APP_SOURCE.replace("to: '/safety'", "to: '/safety-renamed'")
    expect(staleLabels(changed)).toEqual(['/safety'])
    expect(missingLabels(changed)).toEqual(['/safety-renamed'])
  })

  it('every label is owner, member or public', () => {
    for (const label of Object.values(ROUTE_LABELS)) expect(['owner', 'member', 'public']).toContain(label)
  })

  it('the public email-link routes are the ones the app really serves signed out', () => {
    const publicOnes = Object.entries(ROUTE_LABELS).filter(([, l]) => l === 'public').map(([p]) => p)
    for (const p of publicOnes) expect(deletionLinkKind(p)).not.toBeNull()
  })

  it('a screen-table label agrees with the guard flags on its entry', () => {
    const guards = screenGuards(APP_SOURCE)
    expect(Object.keys(guards).length).toBeGreaterThanOrEqual(15)
    for (const [to, g] of Object.entries(guards)) {
      const label = ROUTE_LABELS[to]
      if (g.manage || g.realAccount) expect(label, `${to} has an owner guard`).toBe('owner')
      else expect(label, `${to} has no owner guard`).toBe('member')
    }
  })

  it('every guard note names a labelled route', () => {
    for (const p of Object.keys(GUARD_NOTES)) expect(labelled.has(p)).toBe(true)
  })
})

// ---- the member cannot open an owner screen ----

afterEach(() => vi.clearAllMocks())

function renderAs(path: string, who: 'owner' | 'planMember' | 'fullAppMember'): string {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const owner = who === 'owner'
  client.setQueryData(['me'], { id: 1, username: 'u', role: owner ? 'owner' : 'member', is_superuser: owner })
  client.setQueryData(['plan'], {
    plan: owner ? 'owner' : who === 'planMember' ? 'free' : 'all',
    unrestricted: who !== 'planMember',
    can_manage_plans: owner,
    can_see_real_account: owner,
    plans_enabled: who === 'planMember',
    brain_enabled: false,
    previewing: false,
    features: [],
    limits: {},
  })
  // Brain off keeps the owner in the classic shell, where the screen table is drawn.
  client.setQueryData(['status'], { brain_enabled: false, live_trading_enabled: false })
  return renderToString(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

// Owner routes that App.tsx itself guards with a screen-table flag. The others labelled owner lean on the page or the
// API and are listed in GUARD_NOTES; they are not rendered here because the page body is mocked.
const TABLE_OWNER_ROUTES = Object.entries(screenGuards(APP_SOURCE))
  .filter(([, g]) => g.manage || g.realAccount)
  .map(([to]) => to)

describe('an owner screen does not render for a member', () => {
  it('finds the owner screens in the table', () => {
    expect(TABLE_OWNER_ROUTES.sort()).toEqual(['/admin', '/holdings', '/plans'].sort())
  })

  // /plans is drawn by a separate classic-shell branch before the table, so it is checked by the note below.
  const TABLE_ONLY = TABLE_OWNER_ROUTES.filter((p) => p !== '/plans')

  it.each(TABLE_ONLY.flatMap((p) => (['planMember', 'fullAppMember'] as const).map((w) => [p, w] as const)))(
    '%s for a %s shows "Not in your plan"',
    (path, who) => {
      const html = renderAs(path, who)
      expect(html).toContain('Not in your plan')
      expect(html).not.toContain(`data-page="${{ '/admin': 'AdminUsers', '/holdings': 'Holdings' }[path as '/admin']}"`)
    },
  )

  it.each(TABLE_ONLY)('%s does render for the owner', (path) => {
    const html = renderAs(path, 'owner')
    expect(html).toContain(`data-page="${{ '/admin': 'AdminUsers', '/holdings': 'Holdings' }[path as '/admin']}"`)
  })

  it('a plan member is refused the full-app screens that are labelled member but limited to full-app accounts', () => {
    for (const path of ['/models', '/finance', '/settings', '/brain']) {
      expect(renderAs(path, 'planMember'), path).toContain('Not in your plan')
    }
  })
})
