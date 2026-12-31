// The TradeMind area: a full-screen app of its own (own top menu, own dark
// glowing theme) mounted at /trademind. The classic app is untouched.

import { Suspense, useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, NavLink, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { useMyCapabilities } from '../lib/capabilities'
import { usePlan } from '../lib/plan'

import './scoreChart.css' // before trademind.css, as it was before screens loaded on first use
import './trademind.css'
import { api } from '../api/client'
import { formatDateTime } from '../lib/format'
import { useBrainStatus, useLatestRun } from './live'
import { staleSince } from './stateRules'
import { istDay } from './istDay'
import { istToday } from './pricesAge'
import { runMissedSessions } from './runAge'
import { statusChip } from './statusChip'
import { Card, Icon } from './ui'
import { OfflineBanner } from './PageState'
import { AccountMenuList, logOut } from './AccountMenu'
import PricesBadge from './PricesBadge'
import TopBarAlerts from './TopBarAlerts'
import RealOrdersBadge from './RealOrdersBadge'
import { Tour } from './Tour'
import './beginner/beginner.css'
import './stockpage.css' // shared by the stock parts on many screens; must come before the new-look sheets
import NewLookShell from './NewLookShell'
import { useLook, type Look } from './look'
import { bookOf } from './books'
import StockSearch from './beginner/StockSearch'
// Shared styles, loaded up front: components used on many screens (the Today ideas table, cards, bands, the
// stock page parts) rely on them, so they cannot wait for the screen that happens to import them. Kept in the
// order they had before screens loaded on first use, because later rules win:
// scoreChart, trademind, bell, tour, beginner, stockpage, newlook, tracker, alertHealth, w3, w4, progressChain, w2.
import './alertHealth.css'
import './newlook-w3.css'
import './newlook-w4.css'
import './progressChain.css'
import './newlook-w2.css'
import { explainerOn } from './explainer'
import { ADMIN_SECTION, matches, resolveSection, splitLabel, visiblePages, visibleSections } from './menu'
import { PageLoading, lazyPage } from '../lib/lazyPage'

// Screens load the first time they are opened (see lib/lazyPage).
const Today = lazyPage(() => import('./pages/Today'))
const Account = lazyPage(() => import('./Account'))
const Market = lazyPage(() => import('./pages/Market'))
const MarketNew = lazyPage(() => import('./pages/MarketNew'))
const EvidenceNew = lazyPage(() => import('./pages/EvidenceNew'))
const EvidenceIndex = lazyPage(() => import('./pages/EvidenceIndex'))
const ResearchJournal = lazyPage(() => import('./pages/ResearchJournal'))
const ValidationRuns = lazyPage(() => import('./pages/ValidationRuns'))
const HistoryNew = lazyPage(() => import('./pages/HistoryNew'))
const AdminHome = lazyPage(() => import('./pages/AdminHome'))
const Opportunities = lazyPage(() => import('./pages/Opportunities'))
const Watchlist = lazyPage(() => import('./pages/Watchlist'))
const Compare = lazyPage(() => import('./pages/Compare'))
const PaperPositions = lazyPage(() => import('./pages/PaperPositions'))
const ShadowTest = lazyPage(() => import('./pages/ShadowTest'))
const StockAnalysis = lazyPage(() => import('./pages/StockAnalysis'))
const ManualTest = lazyPage(() => import('./pages/ManualTest'))
const StockDetail = lazyPage(() => import('./pages/StockDetail'))
const StockNew = lazyPage(() => import('./pages/StockNew'))
const DiscoverNew = lazyPage(() => import('./pages/DiscoverNew'))
const PortfolioNew = lazyPage(() => import('./pages/PortfolioNew'))
const WatchlistNew = lazyPage(() => import('./pages/WatchlistNew'))
const GrowwTracker = lazyPage(() => import('./pages/GrowwTracker'))
const Portfolio = lazyPage(() => import('./pages/Portfolio'))
const Positions = lazyPage(() => import('./pages/Positions'))
const AIDecision = lazyPage(() => import('./pages/AIDecision'))
const Risk = lazyPage(() => import('./pages/Risk'))
const Learn = lazyPage(() => import('./pages/Learn'))
const System = lazyPage(() => import('./pages/System'))
const Control = lazyPage(() => import('./pages/Control'))
const GoLive = lazyPage(() => import('./pages/GoLive'))
const Records = lazyPage(() => import('./pages/Records'))
const MyHoldings = lazyPage(() => import('./pages/MyHoldings'))
const Setup = lazyPage(() => import('./pages/Setup'))
const Observatory = lazyPage(() => import('./pages/Observatory'))
const PaperObservatory = lazyPage(() => import('./pages/PaperObservatory'))
const Invites = lazyPage(() => import('./pages/Invites'))
const Explainer = lazyPage(() => import('./pages/Explainer'))
const Jobs = lazyPage(() => import('./pages/Jobs'))
const Alerts = lazyPage(() => import('./pages/Alerts'))
const AdminUsers = lazyPage(() => import('../pages/AdminUsers'))
const PlansManager = lazyPage(() => import('../pages/PlansManager'))

// The menu lives in ./menu.ts (five sections: Today, Discover, Portfolio, Insights, Admin).

// The brain chip's wording lives in ./statusChip.ts ("Brain: up to date", never "LIVE").

type TradeMindAppProps = {
  /** Owner / full-app account: control room, go-live, Zerodha chip, setup. */
  ownerConsole?: boolean
}

// A tab name with its Paper/Real tag kept visible (as a small pill on a phone, where the text is shortened).
function TabLabel({ label }: { label: string }) {
  const { text, tag } = splitLabel(label)
  if (!tag) return <>{label}</>
  return (
    <>
      {text}{' '}
      <span className={`tm-tabtag tm-tabtag-${tag.toLowerCase()}`}>
        <i>(</i>
        {tag}
        <i>)</i>
      </span>
    </>
  )
}

/** Both looks: the classic dark top-menu app (default) or the new light sidebar app. Same pages, same API. */
export default function TradeMindApp({ ownerConsole = false }: TradeMindAppProps) {
  const [look] = useLook()
  return look === 'new' ? <NewLookShell ownerConsole={ownerConsole} /> : <ClassicShell ownerConsole={ownerConsole} />
}

/** What both shells show around the pages: the menu for this viewer, the Paper/Real strip, the brain chip. */
export function useShell(ownerConsole: boolean, look: Look = 'classic') {
  const status = useBrainStatus()
  const latest = useLatestRun()
  // Only the account named in REAL_ACCOUNT_USERS may see the real Zerodha tab (the server enforces it too).
  // seesAll: the owner, or a tester while plans are off. Stock search reads /instruments, which no plan opens to
  // members, so they do not get the box (the server would refuse it anyway).
  const { canSeeRealAccount, seesAll } = usePlan()
  const location = useLocation()
  // Also read for everyone on a Portfolio screen, so the Paper strip can warn a non-owner if the server is ever not
  // in paper mode. Everything else that uses it stays owner-only (each use checks ownerConsole).
  const broker = useQuery({ queryKey: ['status'], queryFn: api.status, enabled: ownerConsole || bookOf(location.pathname) != null })
  // tr3: manual practice buys are for the owner or a tester only (the server checks the role too).
  const me = useQuery({ queryKey: ['me'], queryFn: api.me, retry: false, enabled: !ownerConsole })
  const manualTest = ownerConsole || me.data?.role === 'tester'
  // The owner's explainer (TM-064) is off by default: its tab appears only when the server says it is on.
  const caps = useMyCapabilities()
  const assistant = ownerConsole && explainerOn(caps.data)
  const sections = visibleSections(ownerConsole)
  const section = resolveSection(location.pathname, ownerConsole)
  // The row under the bar lists only pages this account can open.
  // Testing is left out of the row while paper testing is off; its URL is still routed (see the testing Route).
  const testingOn = broker.data?.paper_tester_enabled !== false
  // In the new look, Portfolio opens the test trades for the owner and testers (PortfolioRoute): the strip says so.
  const book = bookOf(location.pathname, look === 'new' && manualTest && (testingOn || !ownerConsole))
  const pages = visiblePages(section, ownerConsole, { testingOn, realAccount: canSeeRealAccount, manualTest, assistant })
  // One strip per Portfolio screen this viewer may open (a non-owner on an owner-only URL is being redirected, so
  // no Real strip flashes first). Testing is always paper money, so it never gets the real-money warning.
  const showBook = book != null && visiblePages(section, ownerConsole, { realAccount: canSeeRealAccount, manualTest }).some((p) => matches(location.pathname, p.to))
  const paperButNotPaper =
    book?.kind === 'paper' &&
    !matches(location.pathname, '/trademind/testing') &&
    !matches(location.pathname, '/trademind/manual-test') &&
    broker.data != null &&
    broker.data.trading_mode !== 'paper'
  const chip = statusChip(status, {
    runAt: latest.data ? formatDateTime(latest.data.started_at) : null,
    refreshFailing: staleSince(latest) != null,
    runDay: latest.data ? istDay(latest.data.started_at) : null,
    missedDays: latest.data ? runMissedSessions(latest.data.started_at, istToday(new Date())) : 0,
  })
  return {
    canSeeRealAccount,
    manualTest,
    assistant,
    seesAll,
    location,
    book,
    broker,
    sections,
    section,
    testingOn,
    pages,
    showBook,
    paperButNotPaper,
    chip,
  }
}

function ClassicShell({ ownerConsole }: { ownerConsole: boolean }) {
  const [, setLook] = useLook()
  const {
    canSeeRealAccount,
    manualTest,
    assistant,
    seesAll,
    location,
    book,
    broker,
    sections,
    section,
    pages,
    showBook,
    paperButNotPaper,
    chip,
  } = useShell(ownerConsole)
  const [menuOpen, setMenuOpen] = useState(false)
  useEffect(() => setMenuOpen(false), [location.pathname])
  useEffect(() => {
    if (!menuOpen) return
    const close = (e: Event) => {
      if (!(e.target as HTMLElement).closest?.('.tm-menu')) setMenuOpen(false)
    }
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setMenuOpen(false)
    document.addEventListener('pointerdown', close)
    document.addEventListener('keydown', esc)
    return () => {
      document.removeEventListener('pointerdown', close)
      document.removeEventListener('keydown', esc)
    }
  }, [menuOpen])

  return (
    <div className="tm">
      <header className="tm-topbar">
        <Link to="/trademind" className="tm-logo" style={{ color: 'inherit', textDecoration: 'none' }}>
          <span className="tm-logo-mark" />
          TradeMind
        </Link>
        <nav className="tm-nav" aria-label="Sections">
          {sections.map((sec) => (
            <Link
              key={sec.id}
              to={visiblePages(sec, ownerConsole, { realAccount: canSeeRealAccount, manualTest })[0]!.to}
              className={sec.id === section.id ? 'active' : ''}
              data-testid={`nav-${sec.id}`}
            >
              {sec.label}
            </Link>
          ))}
        </nav>
        {(ownerConsole || seesAll) && <StockSearch />}
        <div className="tm-topbar-right">
          {/* One chip for the market clock and the prices' age (was two). */}
          <PricesBadge />
          {ownerConsole && broker.data && (
            <Link
              to="/trademind/control"
              className={`tm-zchip tm-zerodha-chip ${broker.data.broker_authenticated ? 'tm-zchip-ok' : ''}`}
              title="Open the control room"
            >
              {broker.data.broker_authenticated ? 'Zerodha connected' : 'Zerodha: not logged in'}
            </Link>
          )}
          {/* oa8: alerts bell + trading-stage chip, owner only (the server refuses everyone else). */}
          {ownerConsole && <TopBarAlerts />}
          <span className={`tm-status-chip ${chip.ok ? 'tm-status-chip-ok' : ''}`} title={chip.title} data-testid="brain-chip">
            {chip.label}
          </span>
          {ownerConsole ? (
            <div className="tm-menu">
              <button
                className="tm-avatar"
                aria-haspopup="menu"
                aria-expanded={menuOpen}
                title="Your account and settings"
                onClick={() => setMenuOpen((o) => !o)}
              >
                <Icon.User />
              </button>
              {/* The Admin pages, then Log out (moved off the bar for the owner, so the bar stays on one line). */}
              {menuOpen && (
                <AccountMenuList
                  pages={[{ to: '/trademind/account', label: 'Account and plan' }, ...ADMIN_SECTION.pages.filter((p) => assistant || !p.assistant)]}
                  onNewLook={() => setLook('new')}
                />
              )}
            </div>
          ) : (
            <Link to="/trademind/account" className="tm-avatar" title="Your account and plan">
              <Icon.User />
            </Link>
          )}
          {/* The owner switches look from the account menu (the bar is full); everyone else from the bar. */}
          {!ownerConsole && (
            <button
              type="button"
              className="tm-look-switch"
              title="Switch to the new light look. You can switch back at any time; nothing else changes."
              onClick={() => setLook('new')}
              data-testid="look-switch"
            >
              New look
            </button>
          )}
          <Tour realAccount={ownerConsole && canSeeRealAccount} />
          {!ownerConsole && (
            <button type="button" className="tm-logout" title="Log out of this app" onClick={logOut}>
              Log out
            </button>
          )}
        </div>
      </header>
      {/* tr5: are real Zerodha orders from My Holdings switched on? Real-account owner only. It sits on a thin strip
          right under the bar, because the bar has no room left for it (CI measured 0px spare with it inside). */}
      {ownerConsole && canSeeRealAccount && <RealOrdersBadge />}
      {pages.length > 1 && (
        <nav className="tm-subnav" aria-label={`${section.label} pages`} data-testid="subnav">
          {pages.map((pg) => (
            <NavLink key={pg.to} to={pg.to} end={pg.end} className={({ isActive }) => (isActive ? 'active' : '')}>
              <TabLabel label={pg.label} />
            </NavLink>
          ))}
        </nav>
      )}
      {book && showBook && (
        <div className={`tm-bookstrip tm-bookstrip-${book.kind}`} data-testid="book-strip" data-book={book.kind}>
          <span className="tm-booktag">{book.kind === 'real' ? 'Real' : 'Paper'}</span>
          <span>
            <strong>{book.name}.</strong> {book.note}
            {paperButNotPaper && (
              <strong className="tm-neg"> Warning: the server is not in paper mode, so these figures may be real money.</strong>
            )}
          </span>
        </div>
      )}
      <OfflineBanner />

      <TradeMindRoutes ownerConsole={ownerConsole} testingOff={broker.data?.paper_tester_enabled === false} realAccount={canSeeRealAccount} look="classic" />
    </div>
  )
}

/** Manual practice buys: the owner or a tester. Anyone else goes back to Today (the server refuses them too). */
function ManualTestRoute({ ownerConsole }: { ownerConsole: boolean }) {
  const me = useQuery({ queryKey: ['me'], queryFn: api.me, retry: false, enabled: !ownerConsole })
  if (ownerConsole || me.data?.role === 'tester') return <ManualTest />
  return me.isLoading ? null : <Navigate to="/trademind" replace />
}

/** New look: Portfolio opens the manual test trades for the owner (while testing is on) and for a tester, whose
 *  account may read only that book. Everyone else gets the bot's paper overview. */
function PortfolioRoute({ ownerConsole, testingOff }: { ownerConsole: boolean; testingOff: boolean }) {
  const me = useQuery({ queryKey: ['me'], queryFn: api.me, retry: false, enabled: !ownerConsole })
  if (!ownerConsole && me.isLoading) return <PageLoading />
  const tester = !ownerConsole && me.data?.role === 'tester'
  if (tester && testingOff) {
    // A tester may read only the test book, so the bot's overview would be a page of refusals.
    return (
      <div className="tm-page tm-grid">
        <Card glow title="Testing is switched off" sub="There are no test trades to show right now.">
          <p>Nothing is broken. The owner has switched off manual practice trades, so this page is empty until they are back on.</p>
        </Card>
      </div>
    )
  }
  const testTrades = tester || (ownerConsole && !testingOff)
  return testTrades ? <PaperPositions owner={ownerConsole} /> : <PortfolioNew owner={ownerConsole} />
}

/** The page routes, shared by both looks. Only Today differs: the new look opens the answer-first Today. */
export function TradeMindRoutes({
  ownerConsole,
  testingOff,
  realAccount,
  look,
}: {
  ownerConsole: boolean
  /** Paper testing switched off on the server (PAPER_TESTER_ENABLED). */
  testingOff: boolean
  /** This account may see the real Zerodha account (REAL_ACCOUNT_USERS). */
  realAccount: boolean
  look: Look
}) {
  return (
    <>
    {/* Rendered outside any parent <Route>, so the paths are anchored here. */}
    <Suspense fallback={<PageLoading />}>
    <Routes>
      <Route path="/trademind">
        {/* oa5: one Today page (the old Home + Swing Picks). /trademind/dashboard keeps working: Today at the pick list. */}
        <Route index element={<Today owner={ownerConsole} answerFirst={look === 'new'} />} />
        <Route path="dashboard" element={<Today owner={ownerConsole} focus="picks" />} />
        <Route path="market" element={look === 'new' ? <MarketNew /> : <Market />} />
        <Route path="opportunities" element={look === 'new' ? <DiscoverNew /> : <Opportunities />} />
        {/* New look: everyone's own list (/me/watchlist). Classic: the owner's shared watchlist, unchanged. */}
        <Route
          path="watchlist"
          element={look === 'new' ? <WatchlistNew /> : ownerConsole ? <Watchlist /> : <Navigate to="/trademind/opportunities" replace />}
        />
        {/* Groww Tracker: everyone's own followed stocks (/me/watchlist/tracker); same page in both looks. */}
        <Route path="groww-tracker" element={<GrowwTracker />} />
        {/* Stock Compare: price changes side by side. Owner only, like the Company tab it sits beside. */}
        <Route path="compare" element={ownerConsole ? <Compare /> : <Navigate to="/trademind/opportunities" replace />} />
        <Route path="stock/:symbol" element={look === 'new' ? <StockNew owner={ownerConsole} /> : <StockDetail />} />
        <Route
          path="stock/:symbol/analysis"
          element={look === 'new' ? <StockAnalysis owner={ownerConsole} /> : <StockDetail />}
        />
        {/* New look, owner and testers: the Open positions screen. Everyone else keeps the paper overview. */}
        <Route
          path="portfolio"
          element={look === 'new' ? <PortfolioRoute ownerConsole={ownerConsole} testingOff={testingOff} /> : <Portfolio />}
        />
        {/* The old paper overview, still reachable by URL for the owner. */}
        <Route path="overview" element={look === 'new' ? <PortfolioNew owner={ownerConsole} /> : <Navigate to="/trademind/portfolio" replace />} />
        <Route path="positions" element={<Positions />} />
        <Route path="positions/:symbol" element={<Positions />} />
        <Route
          path="testing"
          element={
            !ownerConsole ? (
              // New look: Portfolio shows a tester the same test trades.
              <Navigate to={look === 'new' ? '/trademind/portfolio' : '/trademind/positions'} replace />
            ) : testingOff ? (
              <div className="tm-page tm-grid">
                <Card glow title="Testing is switched off" sub="Paper testing is not turned on for this server.">
                  <p>
                    Nothing is broken. The owner switch for manual paper trades (PAPER_TESTER_ENABLED) is off on the
                    server, so buying here is refused. Your real Positions tab is not affected.
                  </p>
                </Card>
              </div>
            ) : (
              <PaperPositions owner />
            )
          }
        />
        <Route path="account" element={<Account />} />
        <Route path="manual-test" element={<ManualTestRoute ownerConsole={ownerConsole} />} />
        <Route path="ai" element={<AIDecision />} />
        <Route path="ai/:symbol" element={<AIDecision />} />
        <Route path="observatory" element={ownerConsole ? <Observatory /> : <Navigate to="/trademind" replace />} />
        <Route path="paper-observatory" element={ownerConsole ? <PaperObservatory /> : <Navigate to="/trademind" replace />} />
        <Route path="evidence-index" element={ownerConsole ? <EvidenceIndex /> : <Navigate to="/trademind" replace />} />
        <Route path="research-journal" element={ownerConsole ? <ResearchJournal /> : <Navigate to="/trademind" replace />} />
        <Route path="evidence-index/runs" element={ownerConsole ? <ValidationRuns /> : <Navigate to="/trademind" replace />} />
        <Route path="risk" element={ownerConsole ? <Risk /> : <Navigate to="/trademind" replace />} />
        <Route path="learn" element={look === 'new' ? <EvidenceNew owner={ownerConsole} /> : <Learn />} />
        <Route path="system" element={ownerConsole ? <System /> : <Navigate to="/trademind" replace />} />
        {/* New look only: the Admin home (status + safety switches, read only). Classic goes to Control. */}
        <Route path="admin" element={!ownerConsole ? <Navigate to="/trademind" replace /> : look === 'new' ? <AdminHome /> : <Navigate to="/trademind/control" replace />} />
        <Route path="control" element={ownerConsole ? <Control /> : <Navigate to="/trademind" replace />} />
        <Route path="golive" element={ownerConsole ? <GoLive /> : <Navigate to="/trademind" replace />} />
        <Route path="shadow-test" element={look === 'new' && ownerConsole ? <ShadowTest /> : <Navigate to="/trademind" replace />} />
        <Route path="records" element={look === 'new' ? <HistoryNew owner={ownerConsole} /> : <Records />} />
        <Route path="holdings" element={ownerConsole && realAccount ? <MyHoldings /> : <Navigate to="/trademind/portfolio" replace />} />
        <Route path="setup" element={ownerConsole ? <Setup /> : <Navigate to="/trademind" replace />} />
        <Route path="explainer" element={ownerConsole ? <Explainer /> : <Navigate to="/trademind" replace />} />
        <Route path="jobs" element={ownerConsole ? <Jobs /> : <Navigate to="/trademind" replace />} />
        <Route path="invites" element={ownerConsole ? <Invites /> : <Navigate to="/trademind" replace />} />
        <Route path="alerts" element={ownerConsole ? <Alerts /> : <Navigate to="/trademind" replace />} />
        {/* Admin > Plans: the existing Plans manager, unchanged (it keeps its own owner check too). */}
        <Route path="people" element={ownerConsole ? <div className="tm-page"><AdminUsers /></div> : <Navigate to="/trademind" replace />} />
        <Route path="plans" element={ownerConsole ? <div className="tm-page"><PlansManager /></div> : <Navigate to="/trademind" replace />} />
        <Route path="*" element={<Navigate to="/trademind" replace />} />
      </Route>
    </Routes>
    </Suspense>
    </>
  )
}
