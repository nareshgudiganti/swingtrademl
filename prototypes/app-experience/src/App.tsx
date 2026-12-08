// The prototype shell: the real app's new-look frame (sidebar + top bar, newlook.css), plus three demo controls in
// the top bar: As of (point-in-time), Role (who is looking) and Desktop/Phone. Hash routes, no server.

import { useCallback, useEffect, useMemo, useState, useSyncExternalStore, type ReactNode } from 'react'

import { CENTRAL } from './intel/central'
import { canSee, ROLE_LABEL, SCREENS, type ScreenId } from './intel/roles'
import { latestSession } from './intel/select'
import type { Role } from './intel/types'
import { Dashboard, Today } from './screens/Home'
import { Market, Observatory, Reports } from './screens/Insight'
import { GrowwTracker, Portfolio } from './screens/Money'
import { Admin, Inventory, Settings } from './screens/Owner'
import { Discover, StockPage, Watchlist } from './screens/Stocks'
import { day, Locked, ProtoCtx, type Proto } from './ui'

const subscribe = (cb: () => void) => {
  window.addEventListener('hashchange', cb)
  return () => window.removeEventListener('hashchange', cb)
}
const hashPath = () => window.location.hash.replace(/^#/, '') || '/today'

export function route(path: string): { screen: ScreenId; id?: number } {
  const [, first, second] = path.split('/')
  if (first === 'stock' && second && /^\d+$/.test(second)) return { screen: 'stock', id: Number(second) }
  const s = SCREENS.find((x) => x.id === first)
  return { screen: s ? s.id : 'today' }
}

const TABS: ScreenId[] = ['today', 'discover', 'portfolio', 'watchlist']

function initialWatch(role: Role) {
  return new Set(CENTRAL.watchlist.filter((w) => w.user === role).map((w) => w.security_id))
}

export default function App() {
  const path = useSyncExternalStore(subscribe, hashPath)
  const [role, setRole] = useState<Role>('owner')
  const [asOf, setAsOf] = useState(latestSession())
  const [phone, setPhone] = useState(false)
  const [more, setMore] = useState(false)
  const [watchByRole, setWatchByRole] = useState<Record<Role, Set<number>>>(() => ({
    owner: initialWatch('owner'), tester: initialWatch('tester'), member: initialWatch('member'), free: initialWatch('free'),
  }))
  const go = useCallback((to: string) => {
    window.location.hash = to
    setMore(false)
    window.scrollTo(0, 0)
  }, [])
  useEffect(() => {
    document.title = 'TradeMind prototype (fictional data)'
  }, [])
  const watch = watchByRole[role]
  const toggleWatch = useCallback(
    (id: number) =>
      setWatchByRole((prev) => {
        const next = new Set(prev[role])
        if (next.has(id)) next.delete(id)
        else next.add(id)
        return { ...prev, [role]: next }
      }),
    [role],
  )
  const ctx: Proto = useMemo(() => ({ role, asOf, path, go, watch, toggleWatch }), [role, asOf, path, go, watch, toggleWatch])
  const r = route(path)
  const def = SCREENS.find((s) => s.id === r.screen)!
  const menu = SCREENS.filter((s) => s.inMenu && canSee(role, s.id))
  const activeMenu = r.screen === 'stock' ? 'discover' : r.screen

  let body: ReactNode
  if (!canSee(role, r.screen)) body = <Locked why={def.whyHidden ?? 'Not available for this account.'} />
  else
    body = {
      dashboard: <Dashboard />, today: <Today />, discover: <Discover />, stock: <StockPage id={r.id ?? 1001} />,
      watchlist: <Watchlist />, portfolio: <Portfolio />, groww: <GrowwTracker />, market: <Market />,
      reports: <Reports />, observatory: <Observatory />, admin: <Admin />, settings: <Settings />, inventory: <Inventory />,
    }[r.screen]

  const link = (id: ScreenId, label: string, cls: string) => (
    <a key={id} href={`#/${id}`} className={`${cls} ${activeMenu === id ? 'active' : ''}`} onClick={(e) => { e.preventDefault(); go(`/${id}`) }} data-testid={`nav-${id}`}>
      {label}
    </a>
  )

  return (
    <ProtoCtx.Provider value={ctx}>
      <div className="pm-ribbon" role="note">Prototype · fictional stocks, prices and people · practice only · not investment advice</div>
      <div className={`pm-stage ${phone ? 'pm-phone' : ''}`}>
        <div className="tm tm-new pm-app" data-look="new">
          <aside className="tmn-side" aria-label="Menu">
            <span className="tmn-logo"><span className="tm-logo-mark" />TradeMind</span>
            <span className="tmn-practice">Practice · paper money</span>
            <nav className="tmn-nav pm-nav" aria-label="Main menu">
              {menu.map((s) => (
                <div key={s.id} className={`tmn-sec ${activeMenu === s.id ? 'open' : ''}`}>
                  {link(s.id, s.label, 'tmn-sec-link')}
                </div>
              ))}
            </nav>
          </aside>
          <div className="tmn-main">
            <header className="tmn-top pm-top">
              <h1 className="tmn-title">{r.screen === 'stock' ? 'Stock' : def.label}</h1>
              <div className="pm-controls">
                <label>As of
                  <select className="tm-select" value={asOf} onChange={(e) => setAsOf(e.target.value)} data-testid="asof">
                    {CENTRAL.sessions.map((d) => <option key={d} value={d}>{day(d)}</option>)}
                  </select>
                </label>
                <label>Role
                  <select className="tm-select" value={role} onChange={(e) => setRole(e.target.value as Role)} data-testid="role">
                    {(['owner', 'tester', 'member', 'free'] as Role[]).map((x) => <option key={x} value={x}>{ROLE_LABEL[x]}</option>)}
                  </select>
                </label>
                <div className="tm-seg pm-seg" role="group" aria-label="Layout">
                  <button type="button" className={!phone ? 'active' : ''} aria-pressed={!phone} onClick={() => setPhone(false)}>Desktop</button>
                  <button type="button" className={phone ? 'active' : ''} aria-pressed={phone} onClick={() => setPhone(true)} data-testid="phone">Phone</button>
                </div>
              </div>
            </header>
            <main className="pm-main">{body}</main>
          </div>
          <nav className="pm-tabs" aria-label="Main menu (phone)">
            {TABS.filter((t) => canSee(role, t)).map((t) => link(t, SCREENS.find((s) => s.id === t)!.label, 'pm-tab'))}
            <button type="button" className={`pm-tab ${more ? 'active' : ''}`} onClick={() => setMore((v) => !v)} aria-expanded={more}>More</button>
          </nav>
          {more && (
            <div className="pm-more" role="dialog" aria-label="More screens">
              {menu.filter((s) => !TABS.includes(s.id)).map((s) => link(s.id, s.label, 'pm-more-link'))}
            </div>
          )}
        </div>
      </div>
    </ProtoCtx.Provider>
  )
}
