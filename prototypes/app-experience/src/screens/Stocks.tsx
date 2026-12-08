// 3. Discover, 4. Stock details, 5. Watchlist. One security_id links all three, and the stock page shows where the
// same company appears elsewhere (watchlist, practice book, Groww file) whatever each source calls it.

import { useState } from 'react'

import { scorePoints } from '../../../../frontend/src/trademind/scoreText'
import { CENTRAL } from '../intel/central'
import { LIMITS } from '../intel/roles'
import { dayRows, evidenceFor, freshnessState, historyFor, intelDetail, marketOn, model, positionsFor, rowFor, security } from '../intel/select'
import type { Horizon } from '../intel/types'
import { Card, DataChips, day, Empty, Headline, inr, LineChart, Nav, pct, Provenance, Score, StockLink, tone, useProto, Word } from '../ui'
import { MarketBadge } from './Home'

function WatchButton({ id }: { id: number }) {
  const { watch, toggleWatch } = useProto()
  const on = watch.has(id)
  return (
    <button type="button" className={`tm-btn ${on ? '' : 'tm-btn-ghost'} pm-btn-sm`} onClick={() => toggleWatch(id)} aria-pressed={on}>
      {on ? '★ Watching' : '☆ Watch'}
    </button>
  )
}

export function Discover() {
  const { role, asOf } = useProto()
  const lim = LIMITS[role]
  const [word, setWord] = useState('all')
  const [sector, setSector] = useState('all')
  const [horizon, setHorizon] = useState<Horizon>(5)
  const sectors = [...new Set(CENTRAL.securities.map((s) => s.sector))].sort()
  let rows = dayRows(asOf, horizon).filter(
    (r) => (word === 'all' || (r.word ?? 'NONE') === word) && (sector === 'all' || security(r.security_id).sector === sector),
  )
  const total = rows.length
  if (lim.discoverRows) rows = rows.slice(0, lim.discoverRows)
  return (
    <div className="pm-page">
      <Headline sub="Every stock the brain looked at on this day, best score first. The score ranks stocks against each other; it is not a chance of profit.">
        Discover
      </Headline>
      <div className="pm-filters" role="group" aria-label="Filters">
        <label>Decision <select className="tm-select" value={word} onChange={(e) => setWord(e.target.value)}>
          <option value="all">All</option><option value="TRADE">Trade</option><option value="WATCH">Watch</option>
          <option value="WAIT">Wait</option><option value="AVOID">Avoid</option><option value="NONE">No score</option>
        </select></label>
        <label>Sector <select className="tm-select" value={sector} onChange={(e) => setSector(e.target.value)}>
          <option value="all">All</option>{sectors.map((s) => <option key={s}>{s}</option>)}
        </select></label>
        <label>Look-ahead <select className="tm-select" value={horizon} onChange={(e) => setHorizon(Number(e.target.value) as Horizon)}>
          <option value={5}>5 sessions</option>
          {lim.seesResearch && <option value={15}>15 sessions (research)</option>}
        </select></label>
      </div>
      {horizon === 15 && <div className="pm-banner pm-banner-research">Research scores: recorded for testing, never an idea. Nobody should act on them.</div>}
      <Card>
        {rows.length === 0 ? <Empty title="No stock matches these filters" /> : (
          <div className="tm-table-wrap">
            <table className="tm-table pm-table">
              <thead><tr><th>Stock</th><th>Decision</th><th>Score</th><th>Day</th><th>Data</th><th /></tr></thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.security_id}>
                    <td><StockLink id={r.security_id} /></td>
                    <td><Word w={r.word} /></td>
                    <td><Score row={r} /></td>
                    <td className={tone(r.change_pct)}>{pct(r.change_pct)}</td>
                    <td>{r.score === null ? <span className="pm-chip pm-chip-warn">Too new to score</span> : <DataChips row={r} />}</td>
                    <td><WatchButton id={r.security_id} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {lim.discoverRows && total > rows.length && (
          <p className="pm-upsell">The free plan shows the top {lim.discoverRows} of {total} stocks. Pro shows them all.</p>
        )}
      </Card>
    </div>
  )
}

export function StockPage({ id }: { id: number }) {
  const { role, asOf, watch } = useProto()
  const lim = LIMITS[role]
  const [showContract, setShowContract] = useState(false)
  const s = CENTRAL.securities.find((x) => x.security_id === id)
  if (!s) return <Empty title="No stock with this id" />
  const today = rowFor(id, asOf)!
  let hist = historyFor(id, asOf, 5)
  if (lim.historySessions) hist = hist.slice(-lim.historySessions)
  const research = lim.seesResearch ? historyFor(id, asOf, 15) : []
  const m = model(today.model_id)
  const ev = evidenceFor(m.model_id)
  const held = positionsFor(role, asOf).filter((p) => p.security_id === id)
  const growwRow = role !== 'free' ? CENTRAL.groww.find((g) => g.match.security_id === id) : undefined
  return (
    <div className="pm-page">
      <div className="tmn-stock-head pm-stock-head">
        <span className="tm-stock-logo pm-logo pm-logo-lg">{s.symbol.slice(0, 2)}</span>
        <div>
          <h2 className="tmn-stock-name">{s.name}</h2>
          <div className="pm-sub">{s.symbol} · {s.sector} · {s.cap} cap</div>
        </div>
        <div className="pm-stock-right">
          <div className="tmn-stock-price">{today.close === null ? '—' : inr(today.close, 2)}</div>
          <span className={tone(today.change_pct)}>{pct(today.change_pct)}</span>
          <WatchButton id={id} />
        </div>
      </div>

      <div className="pm-grid2">
        <Card title={<>Today: <Word w={today.word} /></>} sub={<>As of {day(asOf)} · market <MarketBadge session={asOf} /></>}>
          {today.score === null ? (
            <Empty title="No score yet">{today.no_score_reason}</Empty>
          ) : (
            <>
              <p><Score row={today} /></p>
              <ul className="tm-bullets">{today.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
            </>
          )}
          <Provenance row={today} show={lim.seesProvenance} />
        </Card>
        <Card title="One company, one id" sub="Every source is matched to this record.">
          <dl className="tm-dl pm-dl">
            <dt>TradeMind id</dt><dd><code>{s.security_id}</code></dd>
            <dt>ISIN</dt><dd><code>{s.isin}</code> <span className="pm-sub">(invented)</span></dd>
            <dt>Symbol</dt><dd>{s.symbol}{s.former_symbols.length > 0 && <span className="pm-sub"> · was {s.former_symbols.join(', ')}</span>}</dd>
            <dt>Groww calls it</dt><dd>{s.broker_name}</dd>
            <dt>Listed</dt><dd>{s.listed_on}</dd>
          </dl>
          <div className="pm-appears">
            <span className="pm-sub">Appears in:</span>
            {watch.has(id) && <Nav to="/watchlist" className="tm-tag tm-tag-violet">Your watchlist</Nav>}
            {held.length > 0 && <Nav to="/portfolio" className="tm-tag tm-tag-green">Practice book</Nav>}
            {growwRow && <Nav to="/groww" className="tm-tag tm-tag-blue">Groww file ({growwRow.broker_symbol})</Nav>}
            {!watch.has(id) && held.length === 0 && !growwRow && <span className="pm-sub">nowhere else yet</span>}
          </div>
        </Card>
      </div>

      <div className="pm-grid2">
        <Card title="Price" sub="Closing price per session">
          <LineChart label={`${s.symbol} closing price`} points={hist.map((r) => ({ x: r.session, y: r.close }))} format={(n) => `₹${n.toFixed(0)}`} />
        </Card>
        <Card title="Score history (5 sessions ahead)" sub="0–100, a ranking number. The model changed on 27 Nov.">
          <LineChart label={`${s.symbol} score history`} points={hist.map((r) => ({ x: r.session, y: scorePoints(r.score) }))} format={(n) => n.toFixed(0)} domain={[0, 100]} />
        </Card>
      </div>

      <Card title="Daily intelligence history" sub={lim.historySessions ? `The ${role} plan shows the last ${lim.historySessions} sessions.` : 'Every session in the window, newest first. Each row is what the brain knew that evening.'}>
        <div className="tm-table-wrap">
          <table className="tm-table pm-table">
            <thead><tr><th>Session</th><th>Market</th><th>Decision</th><th>Score</th><th>Close</th>{lim.seesProvenance && <th>Model</th>}<th>Data</th></tr></thead>
            <tbody>
              {[...hist].reverse().map((r) => (
                <tr key={r.session}>
                  <td>{day(r.session)}</td>
                  <td><MarketBadge session={r.session} /></td>
                  <td><Word w={r.word} /></td>
                  <td><Score row={r} /></td>
                  <td>{r.close === null ? '—' : inr(r.close, 2)}</td>
                  {lim.seesProvenance && <td><code>{r.model_id}</code></td>}
                  <td>{r.score === null ? <span className="pm-chip pm-chip-warn">Too new</span> : <DataChips row={r} />}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      <div className="pm-grid2">
        <Card title="How fresh is the data?" sub={`On ${day(asOf)}`}>
          <ul className="pm-list">
            {(['prices', 'fundamentals', 'news'] as const).map((src) => {
              const st = freshnessState(today, src)
              const at = today.freshness[`${src}_as_of` as const]
              const name = { prices: 'Prices', fundamentals: 'Company results', news: 'News' }[src]
              return (
                <li key={src}>
                  <span>{name}</span>
                  <span className={`pm-chip ${st === 'fresh' ? 'pm-chip-ok' : 'pm-chip-warn'}`}>
                    {st === 'fresh' ? 'Up to date' : st === 'stale' ? `Old: last ${day(at!)}` : 'Not available'}
                  </span>
                </li>
              )
            })}
          </ul>
          {today.missing.length > 0 && <p className="pm-sub">Missing data never makes a decision bolder: a stock with an old price cannot be a Trade.</p>}
        </Card>
        <Card title="How much to trust this model" action={lim.seesProvenance ? <Nav to="/observatory">Research</Nav> : undefined}>
          <p><strong>{m.name}</strong></p>
          <p className="tm-dim">{m.plain}</p>
          <p className="pm-sub">{ev.note}</p>
          {lim.seesProvenance && <p className="pm-sub">Trained {m.trained_on.from} to {m.trained_on.to} · recipe <code>{m.recipe_sha}</code> · approved {m.approved ? `${m.approved.by}, ${m.approved.on}` : 'no'}</p>}
        </Card>
      </div>

      <div className="pm-grid2">
      {research.length > 0 && (
        <Card title="Research: 15 sessions ahead" sub="Owner and testers only. Recorded for testing, never an idea." className="pm-research">
          <LineChart label={`${s.symbol} 15-session research score`} points={research.map((r) => ({ x: r.session, y: scorePoints(r.score) }))} format={(n) => n.toFixed(0)} domain={[0, 100]} />
        </Card>
      )}

      {lim.seesProvenance && (
        <Card title="Integration contract" sub="What this page reads, as the shipped #390 StockIntelligenceDetail shape.">
          <button type="button" className="tm-btn tm-btn-ghost pm-btn-sm" onClick={() => setShowContract((v) => !v)}>
            {showContract ? 'Hide' : 'Show'} the payload for {role}
          </button>
          {showContract && <pre className="pm-json">{JSON.stringify(intelDetail(id, asOf, role), null, 2)}</pre>}
        </Card>
      )}
      </div>
    </div>
  )
}

export function Watchlist() {
  const { asOf, watch, toggleWatch } = useProto()
  const items = [...watch]
  return (
    <div className="pm-page">
      <Headline sub="What changed since you added each stock. Your list only; nobody else sees it.">Watchlist</Headline>
      <Card>
        {items.length === 0 ? (
          <Empty title="Your watchlist is empty">Use ☆ Watch on Discover or a stock page.</Empty>
        ) : (
          <div className="tm-table-wrap">
            <table className="tm-table pm-table">
              <thead><tr><th>Stock</th><th>Added</th><th>Decision then → now</th><th>Score change</th><th>Price change</th><th>Data</th><th /></tr></thead>
              <tbody>
                {items.map((id) => {
                  const added = CENTRAL.watchlist.find((w) => w.security_id === id)?.added_session ?? asOf
                  const from = rowFor(id, added <= asOf ? added : asOf)!
                  const now = rowFor(id, asOf)!
                  const sc = from.score !== null && now.score !== null ? scorePoints(now.score)! - scorePoints(from.score)! : null
                  const pc = from.close && now.close ? ((now.close - from.close) / from.close) * 100 : null
                  return (
                    <tr key={id}>
                      <td><StockLink id={id} /></td>
                      <td>{day(added)}</td>
                      <td><Word w={from.word} /> → <Word w={now.word} /></td>
                      <td className={tone(sc)}>{sc === null ? '—' : `${sc > 0 ? '+' : ''}${sc} points`}</td>
                      <td className={tone(pc)}>{pct(pc)}</td>
                      <td>{now.score === null ? <span className="pm-chip pm-chip-warn">Too new to score</span> : <DataChips row={now} />}</td>
                      <td><button type="button" className="tm-btn tm-btn-ghost pm-btn-sm" onClick={() => toggleWatch(id)}>Remove</button></td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <p className="pm-note">Market on {day(asOf)}: <MarketBadge session={asOf} /> {marketOn(asOf).reason}</p>
    </div>
  )
}
