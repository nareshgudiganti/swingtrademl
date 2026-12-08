// 1. Dashboard and 2. Today Actions. Answer first (owner rule 2026-10-24): one headline, then the few things to look
// at, then the detail. Practice only: there is no button that places, approves or sends anything.

import { CENTRAL } from '../intel/central'
import { dayRows, marketOn, portfolio, positionsFor, rowFor, security } from '../intel/select'
import { Card, DataChips, day, Empty, Headline, HoldWord, inr, LineChart, Nav, pct, Score, StockLink, Tile, tone, useProto, Word } from '../ui'

const MODE_TEXT = { NORMAL: 'Normal', DEFENSIVE: 'Careful', NO_NEW_TRADES: 'No new trades' } as const
const MODE_TAG = { NORMAL: 'green', DEFENSIVE: 'amber', NO_NEW_TRADES: 'red' } as const

export function MarketBadge({ session }: { session: string }) {
  const m = marketOn(session)
  return <span className={`tm-tag tm-tag-${MODE_TAG[m.mode]}`}>{MODE_TEXT[m.mode]}</span>
}

export function Dashboard() {
  const { role, asOf, watch } = useProto()
  const rows = dayRows(asOf)
  const m = marketOn(asOf)
  const book = portfolio(role, asOf)
  const trades = rows.filter((r) => r.word === 'TRADE')
  const watchRows = [...watch].map((id) => rowFor(id, asOf)!).filter(Boolean)
  const issues = rows.filter((r) => r.missing.length > 0 || r.score === null)
  return (
    <div className="pm-page">
      <Headline sub={`Fictional market day ${day(asOf)}. Everything here is practice with invented stocks.`}>
        {trades.length} {trades.length === 1 ? 'idea' : 'ideas'} today · market {MODE_TEXT[m.mode].toLowerCase()} · practice book {pct(((book.value - CENTRAL.starting_cash) / CENTRAL.starting_cash) * 100)}
      </Headline>
      <div className="tmn-tiles tmn-tiles-4 pm-tiles">
        <Tile label="Ideas worth a look" value={trades.length} note={<Nav to="/today">Open Today</Nav>} />
        <Tile label="Market" value={<MarketBadge session={asOf} />} note={<Nav to="/market">Why</Nav>} />
        <Tile label="Practice book" value={inr(book.value)} toneClass={tone(book.value - CENTRAL.starting_cash)} note={<Nav to="/portfolio">Open Portfolio</Nav>} />
        <Tile label="Stocks with data gaps" value={issues.length} note="Shown as chips on each stock" />
      </div>
      <div className="pm-grid2">
        <Card title="Practice book over time" sub="Starting cash ₹10,00,000 (invented)">
          <LineChart label="Practice book value" points={book.equity.map((e) => ({ x: e.session, y: e.value }))} format={(n) => `₹${(n / 100000).toFixed(2)}L`} />
        </Card>
        <Card title="Your watchlist today" action={<Nav to="/watchlist">All</Nav>}>
          {watchRows.length === 0 ? (
            <Empty title="Nothing on your watchlist">Add a stock from Discover or a stock page.</Empty>
          ) : (
            <ul className="pm-list">
              {watchRows.map((r) => (
                <li key={r.security_id}>
                  <StockLink id={r.security_id} />
                  <Word w={r.word} />
                  <span className={tone(r.change_pct)}>{pct(r.change_pct)}</span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
      <Card title="Data freshness on this day" sub="The same chips appear on every screen that shows the stock.">
        <ul className="pm-list">
          {issues.map((r) => (
            <li key={r.security_id}>
              <StockLink id={r.security_id} />
              <span>{r.score === null ? <span className="pm-chip pm-chip-warn">Too new to score</span> : <DataChips row={r} />}</span>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  )
}

export function Today() {
  const { role, asOf } = useProto()
  const rows = dayRows(asOf)
  const m = marketOn(asOf)
  const trades = rows.filter((r) => r.word === 'TRADE')
  const watching = rows.filter((r) => r.word === 'WATCH').slice(0, 3)
  const needs = positionsFor(role, asOf).filter((p) => p.word && p.word !== 'HOLD')
  const head =
    m.mode === 'NO_NEW_TRADES'
      ? 'No new trades today.'
      : trades.length === 0
        ? 'Nothing worth a trade today.'
        : `${trades.length} ${trades.length === 1 ? 'stock is' : 'stocks are'} worth a look today.`
  return (
    <div className="pm-page">
      <Headline sub={needs.length ? `${needs.length} of your practice holdings ${needs.length === 1 ? 'needs' : 'need'} a look.` : 'Your practice holdings are on plan.'}>
        {head}
      </Headline>
      <div className={`tmn-card tmn-market pm-market pm-mode-${m.mode.toLowerCase()}`}>
        <MarketBadge session={asOf} /> <span>{m.reason}</span>
      </div>
      <Card title="Ideas" sub="Practice only. The plan for every idea: sell half at +5%, all at +8%, stop at −4%, out within 15 sessions.">
        {trades.length === 0 ? (
          <Empty title={m.mode === 'NORMAL' ? 'No stock scored high enough today.' : 'The market mode holds new ideas back today.'}>
            {m.mode !== 'NORMAL' && 'Stocks that would have been ideas are shown as Watch below.'}
          </Empty>
        ) : (
          trades.map((r) => (
            <div key={r.security_id} className="tmn-idea pm-idea">
              <StockLink id={r.security_id} />
              <div className="pm-idea-mid">
                <Word w={r.word} /> <Score row={r} />
                <div className="pm-sub">{r.reasons.join(' ')}</div>
              </div>
              <DataChips row={r} />
            </div>
          ))
        )}
      </Card>
      <div className="pm-grid2">
        <Card title="Close to an idea" sub="Watch: good score, but not good enough or held back today.">
          {watching.length === 0 ? <Empty title="None today" /> : (
            <ul className="pm-list">
              {watching.map((r) => (
                <li key={r.security_id}>
                  <StockLink id={r.security_id} /> <Score row={r} /> {r.missing.length > 0 && <DataChips row={r} />}
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card title="Your practice holdings that need a look" action={<Nav to="/portfolio">Portfolio</Nav>}>
          {needs.length === 0 ? <Empty title="Nothing needs you">Every holding is on plan.</Empty> : (
            <ul className="pm-list">
              {needs.map((p) => (
                <li key={p.id}>
                  <StockLink id={p.security_id} />
                  <HoldWord w={p.word} />
                  <span className="pm-sub">{p.word_why}</span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
      <p className="pm-note">Not investment advice. Invented stocks and prices. {security(1001).name} and the rest do not exist.</p>
    </div>
  )
}
