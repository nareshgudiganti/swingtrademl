// 8. Market, 9. Reports and analytics, 10. Research observatory. All computed from the one dataset, so a number on
// Reports is the same number the stock pages and the practice book would give.

import { CENTRAL } from '../intel/central'
import { LIMITS } from '../intel/roles'
import { dayRows, evidenceFor, ideaReport, marketOn, security } from '../intel/select'
import { Card, day, Empty, Headline, LineChart, pct, StockLink, Tile, tone, useProto } from '../ui'
import { MarketBadge } from './Home'

export function Market() {
  const { asOf } = useProto()
  const sessions = CENTRAL.sessions.filter((d) => d <= asOf)
  const m = marketOn(asOf)
  const i = CENTRAL.sessions.indexOf(asOf)
  const from = CENTRAL.sessions[Math.max(0, i - 5)]!
  const bySector = new Map<string, number[]>()
  for (const r of dayRows(asOf)) {
    const then = dayRows(from).find((x) => x.security_id === r.security_id)!
    if (r.close === null || then.close === null) continue
    const sec = security(r.security_id).sector
    bySector.set(sec, [...(bySector.get(sec) ?? []), ((r.close - then.close) / then.close) * 100])
  }
  const sectors = [...bySector.entries()].map(([s, xs]) => ({ s, v: xs.reduce((a, b) => a + b, 0) / xs.length })).sort((a, b) => b.v - a.v)
  return (
    <div className="pm-page">
      <Headline sub={m.reason}>Market: <MarketBadge session={asOf} /></Headline>
      <Card title="Market mode, session by session" sub="Careful and No-new-trades days hold ideas back. They never make the brain bolder.">
        <div className="pm-timeline">
          {sessions.map((d) => {
            const md = marketOn(d)
            const rows = dayRows(d).filter((r) => r.change_pct !== null)
            const up = rows.filter((r) => r.change_pct! > 0).length
            return (
              <div key={d} className={`pm-tl ${d === asOf ? 'pm-tl-now' : ''}`} title={md.reason}>
                <div className="pm-sub">{day(d)}</div>
                <MarketBadge session={d} />
                <div className="pm-sub">{rows.length ? `${up} up · ${rows.length - up} down` : 'first day'}</div>
                {md.index_feed_late && <span className="pm-chip pm-chip-warn">Index data late</span>}
              </div>
            )
          })}
        </div>
      </Card>
      <div className="pm-grid2">
        <Card title="Market index move" sub="Invented index, % change per session">
          <LineChart label="Index change per session" points={sessions.map((d) => ({ x: d, y: marketOn(d).index_change_pct }))} format={(n) => `${n.toFixed(1)}%`} />
        </Card>
        <Card title="Sectors over the last 5 sessions" sub="Average move of the stocks we follow in each sector">
          <table className="tm-table pm-table">
            <tbody>
              {sectors.map(({ s, v }) => (
                <tr key={s}><td>{s}</td><td className={tone(v)}>{pct(v)}</td></tr>
              ))}
            </tbody>
          </table>
        </Card>
      </div>
    </div>
  )
}

export function Reports() {
  const { asOf } = useProto()
  const r = ideaReport(asOf)
  const counts = (['TRADE', 'WATCH', 'WAIT', 'AVOID'] as const).map((w) => ({ w, n: CENTRAL.intel.filter((x) => x.horizon === 5 && x.session <= asOf && x.word === w).length }))
  return (
    <div className="pm-page">
      <Headline sub="Each idea is judged 5 sessions after it was made, against simply buying every stock we follow over the same days. Before costs.">
        {r.finished === 0 ? 'No idea has finished its 5 sessions yet.' : `${r.finished} finished ${r.finished === 1 ? 'idea' : 'ideas'}: ${pct(r.avg_pct)} on average vs ${pct(r.baseline_avg_pct)} for every stock`}
      </Headline>
      <div className="tmn-tiles tmn-tiles-4 pm-tiles">
        <Tile label="Ideas made" value={r.ideas.length} />
        <Tile label="Finished" value={r.finished} note={`${r.ideas.length - r.finished} still running`} />
        <Tile label="Went up" value={r.hit_rate === null ? '—' : `${Math.round(r.hit_rate * 100)}%`} note="of finished ideas" />
        <Tile label="vs every stock" value={r.avg_pct === null || r.baseline_avg_pct === null ? '—' : pct(r.avg_pct - r.baseline_avg_pct)} toneClass={tone(r.avg_pct === null ? null : r.avg_pct - (r.baseline_avg_pct ?? 0))} />
      </div>
      <p className="pm-note">Far too few ideas to judge anything. The research rule is 100 finished ideas before a verdict.</p>
      <div className="pm-grid2">
        <Card title="Every idea and its result">
          {r.ideas.length === 0 ? <Empty title="No ideas up to this day" /> : (
            <table className="tm-table pm-table">
              <thead><tr><th>Made</th><th>Stock</th><th>After 5 sessions</th></tr></thead>
              <tbody>
                {[...r.ideas].reverse().map((i) => (
                  <tr key={`${i.session}-${i.security_id}`}>
                    <td>{day(i.session)}</td>
                    <td><StockLink id={i.security_id} /></td>
                    <td className={tone(i.outcome_pct)}>{i.outcome_pct === null ? <span className="pm-chip">Still running</span> : pct(i.outcome_pct)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
        <Card title="What the brain said, all stocks, all sessions">
          <table className="tm-table pm-table">
            <tbody>{counts.map((c) => <tr key={c.w}><td>{c.w[0] + c.w.slice(1).toLowerCase()}</td><td>{c.n}</td></tr>)}</tbody>
          </table>
          <h4 className="pm-h4">How the numbers are defined</h4>
          <ul className="tm-bullets pm-sub">
            <li>Idea result: close 5 sessions later vs close on the day the idea was made.</li>
            <li>Baseline: the average of every stock we follow over the same 5 sessions.</li>
            <li>Practice profit: realised (sold) plus unrealised (held), both at the day&apos;s close. The same rule on every screen.</li>
          </ul>
        </Card>
      </div>
    </div>
  )
}

const VERDICT = {
  not_enough_yet: { text: 'Not enough evidence yet', tag: 'amber' },
  beats_baseline: { text: 'Beats the baseline', tag: 'green' },
  does_not_beat: { text: 'Does not beat the baseline', tag: 'red' },
  research_only: { text: 'Research only', tag: 'violet' },
} as const
const STATUS = { in_use: { text: 'In use (practice)', tag: 'green' }, research: { text: 'Research', tag: 'violet' }, retired: { text: 'Retired', tag: 'blue' } } as const

export function Observatory() {
  const { role, asOf } = useProto()
  const lim = LIMITS[role]
  const sessions = CENTRAL.sessions.filter((d) => d <= asOf)
  return (
    <div className="pm-page">
      <Headline sub="Which model made each score, what it was trained on, who approved it, and what the evidence says so far.">Research observatory</Headline>
      <Card title="How a score is made" sub="Every score on every screen can be traced back along this chain.">
        <ol className="pm-chain">
          <li><strong>Data snapshot</strong><span className="pm-sub">prices, results, news as of that evening</span></li>
          <li><strong>Recipe</strong><span className="pm-sub">how inputs become features (fixed by a hash)</span></li>
          <li><strong>Model</strong><span className="pm-sub">trained, then approved by the owner</span></li>
          <li><strong>Score</strong><span className="pm-sub">0–100 ranking, stored once, never edited</span></li>
          <li><strong>Decision</strong><span className="pm-sub">Trade / Watch / Wait / Avoid after market and data checks</span></li>
        </ol>
      </Card>
      <Card title="Models">
        <div className="tm-table-wrap">
          <table className="tm-table pm-table">
            <thead><tr><th>Model</th><th>Look-ahead</th><th>Status</th>{lim.seesProvenance && <th>Recipe</th>}<th>Approved</th><th>Evidence</th></tr></thead>
            <tbody>
              {CENTRAL.models.map((m) => {
                const ev = evidenceFor(m.model_id)
                return (
                  <tr key={m.model_id}>
                    <td><strong>{m.name}</strong><div className="pm-sub">{m.plain}</div><div className="pm-sub">Trained on {m.trained_on.from} → {m.trained_on.to}</div></td>
                    <td>{m.horizon} sessions</td>
                    <td><span className={`tm-tag tm-tag-${STATUS[m.status].tag}`}>{STATUS[m.status].text}</span></td>
                    {lim.seesProvenance && <td><code>{m.recipe_sha}</code></td>}
                    <td className="pm-sub">{m.approved ? `${m.approved.by}, ${m.approved.on}` : 'Not approved'}</td>
                    <td><span className={`tm-tag tm-tag-${VERDICT[ev.verdict].tag}`}>{VERDICT[ev.verdict].text}</span></td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </Card>
      <div className="pm-grid2">
        {CENTRAL.evidence.filter((e) => e.model_id !== '10d-r0').map((e) => (
          <Card key={e.evidence_id} title={CENTRAL.models.find((m) => m.model_id === e.model_id)!.name} sub={`${e.period.from} → ${e.period.to}`}>
            <div className="pm-progress" role="img" aria-label={`${e.picks} of ${e.needed_picks} picks`}>
              <span style={{ width: `${Math.min(100, (e.picks / e.needed_picks) * 100)}%` }} />
            </div>
            <p className="pm-sub">{e.picks} of {e.needed_picks} picks needed for a verdict</p>
            <p>Went up {Math.round(e.hit_rate * 100)}% of the time · average {pct(e.avg_return_pct)} vs {pct(e.baseline_avg_return_pct)} for every stock, after costs</p>
            <p className="tm-dim">{e.note}</p>
          </Card>
        ))}
      </div>
      <Card title="Which model scored each session" sub="Provenance over time: the 5-session model changed on 27 Nov.">
        <div className="pm-timeline">
          {sessions.map((d) => {
            const r5 = dayRows(d, 5)[0]!
            return (
              <div key={d} className="pm-tl">
                <div className="pm-sub">{day(d)}</div>
                <code>{r5.model_id}</code>
                {lim.seesResearch && <code className="pm-sub">{dayRows(d, 15)[0]!.model_id}</code>}
                <span className="pm-sub">{r5.snapshot_id}</span>
              </div>
            )
          })}
        </div>
      </Card>
    </div>
  )
}
