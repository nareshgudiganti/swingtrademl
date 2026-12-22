// Paper Trading Observatory (#284, spec section 8): the stored 100-portfolio paper simulation. Owner only, read only.
// Reuses the Brain Observatory's layout (Card, toolbar, tm-table), its error boundary, the shared page states and the
// existing GlowArea chart. Simulated paper portfolios only: never real money.
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'

import { api } from '../../api/client'
import { Card, Tabs } from '../ui'
import { GlowArea } from '../GlowArea'
import { ChecksTab, JournalTab, TodayTab } from './PaperForward'
import { QueryNotice } from '../PageState'
import { RuleText } from '../PaperRuleLabels'
import {
  CAUSE_LABEL, DECIDED_BY_LABEL, EXIT_LABEL, MODE_LABEL, NOT_RECORDED, PAPER_BANNER, PROVENANCE_LABEL,
  countsText, filterActive, filterParams, inrText, orNotRecorded, pctText, runKindText, runLabel, startLabel, statisticsNote,
  type PaperCause, type PaperFilters, type PaperGroup, type PaperPortfolioDetail, type PaperRunSummary,
} from '../paperObservatory'
import { ObservatoryBoundary } from './ObservatoryBoundary'
import { holidays } from '../tradingRules'

const CAUSES: PaperCause[] = ['brain_word', 'risk_gate', 'account_rule']
const GROUP_COLOR: Record<string, string> = { momentum: '#ffb020', model_only: '#5aa9ff', brain_filtered: '#2ee68a' }

export default function PaperObservatory() {
  return <ObservatoryBoundary title="Paper Trading Observatory"><PaperObservatoryPage /></ObservatoryBoundary>
}

const TABS = ['Today', 'Portfolios', 'Journal', 'Checks', 'Historical experiments'] as const

export function PaperObservatoryPage() {
  const [picked, setPicked] = useState<(typeof TABS)[number] | null>(null)
  const [observation, setObservation] = useState<string | null>(null)
  const forward = useQuery({ queryKey: ['paper-forward-runs'], queryFn: api.paperForwardRuns })
  const observations = forward.data?.runs ?? []
  const runKey = observation ?? observations[0]?.run_key ?? null
  // Today is the page to open on; with no daily observation stored yet, the past-data runs are.
  const tab = picked ?? (runKey ? 'Today' : 'Historical experiments')
  const historical = tab === 'Historical experiments'

  const [runId, setRunId] = useState<number | null>(null)
  const [portfolioId, setPortfolioId] = useState<number | null>(null)
  const [fillId, setFillId] = useState<number | null>(null)

  // #379 line 4: the run list can be narrowed to one prediction horizon; one run's view by policy, setup, money and start.
  const [horizon, setHorizon] = useState<number | undefined>(undefined)
  const [filters, setFilters] = useState<PaperFilters>({})
  const runs = useQuery({ queryKey: horizon ? ['paper-runs', horizon] : ['paper-runs'], queryFn: () => api.paperRuns(horizon) })
  // Past-data runs and the daily observation are never listed together.
  const runList = (runs.data?.runs ?? []).filter((r) => r.run_kind !== 'forward')
  const observationRun = (runs.data?.runs ?? []).find((r) => r.run_key === runKey)?.id ?? null
  const chosen = historical ? (runId ?? runList[0]?.id ?? null) : observationRun
  // The whole run is always read: it names the choices (setups, money, starts). A filtered view is a second read.
  const whole = useQuery({
    queryKey: ['paper-run', chosen],
    queryFn: () => api.paperRun(chosen as number),
    enabled: chosen !== null,
  })
  const active = filterActive(filters)
  const narrowed = useQuery({
    queryKey: ['paper-run', chosen, filterParams(filters)],
    queryFn: () => api.paperRun(chosen as number, filterParams(filters)),
    enabled: chosen !== null && active,
  })
  const summary = active ? narrowed : whole

  const pick = (id: number) => { setRunId(id); setPortfolioId(null); setFillId(null); setFilters({}) }

  return (
    <div className="tm-page tm-grid" data-testid="paper-obs-page">
      <Card title="Paper Trading Observatory" sub="Owner only · Simulated paper portfolios · Past-data experiments are kept apart from the daily observation">
        <p className="tm-warn" data-testid="paper-obs-banner"><b>{PAPER_BANNER}</b></p>
        <Tabs tabs={TABS} active={tab} onChange={setPicked} />
        {!historical && observations.length > 1 && (
          <div className="tm-toolbar">
            <label>Observation{' '}
              <select className="tm-select" value={runKey ?? ''} onChange={(e) => setObservation(e.target.value)}>
                {observations.map((r) => <option key={r.run_key} value={r.run_key}>{r.run_key} · from {r.start_session}</option>)}
              </select>
            </label>
          </div>
        )}
        {!historical && <QueryNotice q={forward} what="the daily observations" />}
        {!historical && forward.data && runKey === null && <p className="tm-dim">No daily observation has been started yet.</p>}
        {historical && <><div className="tm-toolbar">
          <label>Prediction horizon{' '}
            <select className="tm-select" data-testid="paper-obs-horizon" value={horizon ?? ''}
              onChange={(e) => { setHorizon(e.target.value ? Number(e.target.value) : undefined); setRunId(null); setFilters({}) }}>
              <option value="">All horizons</option>
              {[5, 10, 15].map((h) => <option key={h} value={h}>{h} days</option>)}
            </select>
          </label>
          <label>Run{' '}
            <select className="tm-select" data-testid="paper-obs-run-select" value={chosen ?? ''}
              disabled={runList.length === 0} onChange={(e) => pick(Number(e.target.value))}>
              {runList.map((r) => <option key={r.id} value={r.id}>{runLabel(r)}</option>)}
            </select>
          </label>
        </div>
        <QueryNotice q={runs} what="the stored runs" />
        {runs.data && runList.length === 0 && (
          <p className="tm-dim" data-testid="paper-obs-empty">
            {horizon ? `No stored run has a ${horizon}-day prediction horizon.` : 'No simulation run is stored yet. Runs appear here after the paper simulation has been run and saved.'}
            {runs.data.note ? ` ${runs.data.note}` : ''}
          </p>
        )}
        </>}
      </Card>

      {tab === 'Today' && runKey && <TodayTab runKey={runKey} />}
      {tab === 'Journal' && runKey && <JournalTab key={runKey} runKey={runKey} />}
      {tab === 'Checks' && runKey && <ChecksTab runKey={runKey} />}

      {tab === 'Portfolios' && runKey && chosen === null && runs.data && (
        <p className="tm-dim">No day of this observation has been stored yet.</p>
      )}
      {(tab === 'Portfolios' || historical) && chosen !== null && (
        <>
          <QueryNotice q={summary} what="this run" notFound="This run is no longer stored." />
          {whole.data && <PaperFilterBar whole={whole.data} filters={filters} onChange={setFilters} matched={summary.data?.filter ?? null} />}
          {summary.data && (
            <RunView s={summary.data} onPortfolio={(id) => { setPortfolioId(id); setFillId(null) }} />
          )}
          {summary.data && portfolioId !== null && (
            <PortfolioView runId={chosen} portfolioId={portfolioId} onFill={setFillId} />
          )}
          {portfolioId !== null && fillId !== null && <TraceView runId={chosen} fillId={fillId} />}
        </>
      )}
    </div>
  )
}

const GROUP_CHOICES: { id: NonNullable<PaperFilters['policy']>; label: string }[] = [
  { id: 'momentum', label: 'Momentum' }, { id: 'model_only', label: 'Model only' }, { id: 'brain_filtered', label: 'Brain-filtered' },
]

/** Narrow one run's view (#379 line 4). The choices come from the whole run; the figures below come from the matching
 *  portfolios only. Display and a plain count: nothing is worked out here. */
export function PaperFilterBar({ whole, filters, onChange, matched }: {
  whole: PaperRunSummary
  filters: PaperFilters
  onChange: (f: PaperFilters) => void
  matched: { matched: number; of: number } | null
}) {
  let holidayList: readonly string[] = []
  try { holidayList = holidays() } catch { /* weekdays only */ }
  const setups = [...new Set(whole.portfolios.map((p) => p.setup_key))].sort()
  const set = (patch: Partial<PaperFilters>) => onChange({ ...filters, ...patch })
  const num = (v: string) => (v === '' ? undefined : Number(v))
  const active = filterActive(filters)
  return (
    <Card title="Narrow the view" sub="Only the portfolios that match every choice are counted below">
      <div className="tm-toolbar" data-testid="paper-obs-filters">
        <label>Group{' '}
          <select className="tm-select" data-testid="paper-obs-filter-policy" value={filters.policy ?? ''}
            onChange={(e) => set({ policy: (e.target.value || undefined) as PaperFilters['policy'] })}>
            <option value="">All three</option>
            {GROUP_CHOICES.map((g) => <option key={g.id} value={g.id}>{g.label}</option>)}
          </select>
        </label>
        <label>Setup{' '}
          <select className="tm-select" data-testid="paper-obs-filter-setup" value={filters.setup ?? ''}
            onChange={(e) => set({ setup: e.target.value || undefined })}>
            <option value="">Every setup</option>
            {setups.map((k) => <option key={k} value={k}>{k}</option>)}
          </select>
        </label>
        <label>Starting money{' '}
          <select className="tm-select" data-testid="paper-obs-filter-balance" value={filters.balanceInr ?? ''}
            onChange={(e) => set({ balanceInr: num(e.target.value) })}>
            <option value="">Any amount</option>
            {whole.balances.map((b) => <option key={b} value={b}>{inrText(b)}</option>)}
          </select>
        </label>
        <label>Start day{' '}
          <select className="tm-select" data-testid="paper-obs-filter-start" value={filters.startOffset ?? ''}
            onChange={(e) => set({ startOffset: num(e.target.value) })}>
            <option value="">Any start</option>
            {whole.starts.map((o) => <option key={o} value={o}>{startLabel(o, whole.run.first_session, holidayList)}</option>)}
          </select>
        </label>
        <label>
          <input type="checkbox" data-testid="paper-obs-filter-validation" checked={!!filters.validation}
            onChange={(e) => set({ validation: e.target.checked || undefined })} />{' '}
          Only the validation portfolio
        </label>
        <button type="button" className="tm-link" data-testid="paper-obs-filter-reset" disabled={!active} onClick={() => onChange({})}>Show everything</button>
      </div>
      {active && matched && (
        <p className="tm-dim" data-testid="paper-obs-filter-count">
          Showing {matched.matched} of {matched.of} portfolios in this run.
          {matched.matched === 0 ? ' None match these choices.' : ''}
        </p>
      )}
    </Card>
  )
}

function holidayListOf(): readonly string[] {
  try { return holidays() } catch { return [] }
}

export function RunView({ s, onPortfolio }: { s: PaperRunSummary; onPortfolio: (id: number) => void }) {
  const r = s.run
  return (
    <>
      <Card title="About this run" sub="What made these decisions">
        <dl className="tm-dl" data-testid="paper-obs-run-meta">
          <dt>Policy version</dt><dd>{r.policy_version ?? `${r.rule_version} (rule version; policy version ${NOT_RECORDED.toLowerCase()})`}</dd>
          <dt>Model</dt><dd>{r.model.name || r.model.version
            ? `${orNotRecorded(r.model.name)} · version ${orNotRecorded(r.model.version)}${r.model.role ? ` (${r.model.role})` : ''}${r.model.train_end ? ` · trained on data up to ${r.model.train_end}` : ''}`
            : NOT_RECORDED}</dd>
          <dt>Prediction horizon</dt><dd>{r.prediction_horizon_days ? `${r.prediction_horizon_days} trading days` : `${r.horizon_days} trading days (rule horizon)`}</dd>
          <dt>Holding period</dt><dd>{r.holding_period_sessions ? `up to ${r.holding_period_sessions} trading days` : NOT_RECORDED}</dd>
          <dt>Time stop of this run</dt><dd data-testid="paper-obs-time-stop">{r.time_stop ? <RuleText rule={r.time_stop} /> : NOT_RECORDED}</dd>
          <dt>The app's own paper trades (v1)</dt><dd>{r.v1_time_stop ? <RuleText rule={r.v1_time_stop} /> : NOT_RECORDED}<span className="tm-dim"> · a different rule: results are never mixed</span></dd>
          <dt>Window</dt><dd>{r.first_session && r.last_session ? `${r.first_session} to ${r.last_session}` : 'No sessions stored'}</dd>
          <dt>Kind</dt><dd>{runKindText(r.run_kind)}</dd>
          <dt>Where the decisions came from</dt><dd data-testid="paper-obs-provenance">{countsText(s.provenance_mix, PROVENANCE_LABEL)}</dd>
          <dt>Market mode days</dt><dd data-testid="paper-obs-modes">{countsText(s.market_mode_coverage, MODE_LABEL)}</dd>
        </dl>
      </Card>

      <Card title="The three groups compared" sub="Same days, same money, same rules — only the way stocks are picked differs">
        <p data-testid="paper-obs-stats-note">{statisticsNote(s.starts.length, s.balances.length)}</p>
        <div className="tm-table-wrap" tabIndex={0} role="region" aria-label="Table, scroll sideways to see more">
          <table className="tm-table" data-testid="paper-obs-groups">
            <thead>
              <tr>
                <th>Group</th><th>Portfolios</th><th>Average return</th><th>Worst fall from a peak</th>
                <th>Finished trades</th><th>Share of trades that made money</th>
                {CAUSES.map((c) => <th key={c}>Held back: {CAUSE_LABEL[c]}</th>)}
                <th>Held back in total</th>
              </tr>
            </thead>
            <tbody>
              {s.groups.map((g) => (
                <tr key={g.policy} data-testid="paper-obs-group-row" data-policy={g.policy}>
                  <td>{g.label}</td>
                  <td className="tm-right">{g.portfolios}{g.zero_trade_portfolios ? ` (${g.zero_trade_portfolios} never traded)` : ''}</td>
                  <td className="tm-right">{pctText(g.mean_return)}</td>
                  <td className="tm-right">{pctText(g.worst_drawdown)}</td>
                  <td className="tm-right">{g.completed_trades}</td>
                  <td className="tm-right">{pctText(g.win_rate, 0)}</td>
                  {CAUSES.map((c) => <td key={c} className="tm-right">{g.blocked[c]}</td>)}
                  <td className="tm-right">{g.blocked.total}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {s.groups.some((g) => !g.blocked_causes_recorded) && (
          <p className="tm-dim">This run did not record who held each pick back; it is worked out from the stored reason text.</p>
        )}
        <p className="tm-dim" data-testid="paper-obs-validation">
          {s.validation_excluded.length
            ? `Left out of every figure: the validation portfolio (${s.validation_excluded.map((v) => `${v.persona_key}, ${v.setup_key}`).join('; ')}). It only checks that the software works.`
            : 'No validation portfolio in this run.'}
        </p>
      </Card>

      <div className="tm-grid tm-cols-3" data-testid="paper-obs-curves">
        {s.groups.map((g) => <GroupCurve key={g.policy} g={g} />)}
      </div>

      <Card title="Portfolios" sub="Pick one to see its days, holdings, buys, sales and held-back picks">
        <div className="tm-table-wrap" tabIndex={0} role="region" aria-label="Table, scroll sideways to see more">
          <table className="tm-table" data-testid="paper-obs-portfolios">
            <thead>
              <tr><th>Portfolio</th><th>Group</th><th>Starting money</th><th>Start day</th><th>Return</th><th>Worst fall</th><th>Buys</th><th>In comparison</th></tr>
            </thead>
            <tbody>
              {s.portfolios.map((p) => (
                <tr key={p.id} data-testid="paper-obs-portfolio-row">
                  <td><button type="button" className="tm-link" onClick={() => onPortfolio(p.id)}>{p.persona_key}</button></td>
                  <td>{s.groups.find((g) => g.policy === p.policy)?.label ?? p.policy}</td>
                  <td className="tm-right">{inrText(p.balance_inr)}</td>
                  <td className="tm-right">{startLabel(p.start_offset, s.run.first_session, holidayListOf())}</td>
                  <td className="tm-right">{pctText(p.return)}</td>
                  <td className="tm-right">{pctText(p.max_drawdown)}</td>
                  <td className="tm-right">{p.fills}</td>
                  <td>{p.counts_in_comparison ? 'Yes' : 'No (validation)'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      <Card title="What this replay cannot show" sub={s.limitations.source === 'run' ? 'Recorded with this run' : 'Standard list (this run did not record its own)'}>
        <ul data-testid="paper-obs-limitations">{s.limitations.items.map((x) => <li key={x}>{x}</li>)}</ul>
      </Card>
    </>
  )
}

function GroupCurve({ g }: { g: PaperGroup }) {
  const data = g.equity_curve.map((p) => ({ t: p.date.slice(5), v: p.value }))
  return (
    <Card title={g.label} sub="Average value of ₹100 started in each portfolio of this group">
      <div data-testid="paper-obs-curve" data-policy={g.policy}>
        {data.length ? (
          <GlowArea data={data} color={GROUP_COLOR[g.policy] ?? '#a08cff'} axes height={160} formatter={(v) => `₹${v.toFixed(1)}`} />
        ) : (
          <p className="tm-dim">No days stored for this group.</p>
        )}
      </div>
    </Card>
  )
}

function PortfolioView({ runId, portfolioId, onFill }: { runId: number; portfolioId: number; onFill: (id: number) => void }) {
  const q = useQuery({ queryKey: ['paper-portfolio', runId, portfolioId], queryFn: () => api.paperPortfolio(runId, portfolioId) })
  return (
    <Card title="Portfolio detail" sub="Every row below is stored; nothing is recomputed">
      <QueryNotice q={q} what="this portfolio" notFound="This portfolio is not in the selected run." />
      {q.data && <PortfolioBody d={q.data} onFill={onFill} />}
    </Card>
  )
}

export function PortfolioBody({ d, onFill }: { d: PaperPortfolioDetail; onFill: (id: number) => void }) {
  const p = d.portfolio
  const curve = d.days.map((x) => ({ t: x.date.slice(5), v: x.equity }))
  const lastHoldings = d.holdings[d.holdings.length - 1]
  return (
    <div data-testid="paper-obs-portfolio">
      <h3>{p.persona_key} · {inrText(p.balance_inr)} · {p.counts_in_comparison ? 'in the comparison' : 'validation only (in no figure)'}</h3>
      {curve.length ? <GlowArea data={curve} axes height={160} formatter={(v) => inrText(v)} /> : <p className="tm-dim">No days stored.</p>}
      <p className="tm-dim">Worst fall from a peak: {pctText(p.max_drawdown)}</p>

      <h4>Buys</h4>
      {d.fills.length === 0 ? <p className="tm-dim">No buys.</p> : (
        <div className="tm-table-wrap" tabIndex={0} role="region" aria-label="Table, scroll sideways to see more">
          <table className="tm-table" data-testid="paper-obs-fills">
            <thead><tr><th>Day</th><th>Stock</th><th>Shares</th><th>Price</th><th>Cost with charges</th><th>Where it came from</th><th /></tr></thead>
            <tbody>
              {d.fills.map((f) => (
                <tr key={f.id}>
                  <td>{f.date}</td><td>{f.symbol}</td><td className="tm-right">{f.qty}</td>
                  <td className="tm-right">{inrText(f.price)}</td><td className="tm-right">{inrText(f.cost)}</td>
                  <td>{f.provenance ? (PROVENANCE_LABEL[f.provenance] ?? f.provenance) : NOT_RECORDED}</td>
                  <td><button type="button" className="tm-link" data-testid="paper-obs-trace-btn" onClick={() => onFill(f.id)}>Trace</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <h4>Sales</h4>
      {d.exits.length === 0 ? <p className="tm-dim">No sales.</p> : (
        <div className="tm-table-wrap" tabIndex={0} role="region" aria-label="Table, scroll sideways to see more">
          <table className="tm-table" data-testid="paper-obs-exits">
            <thead><tr><th>Day</th><th>Stock</th><th>Why</th><th>Shares</th><th>Price</th><th>Money back</th></tr></thead>
            <tbody>
              {d.exits.map((x) => (
                <tr key={x.id}>
                  <td>{x.date}</td><td>{x.symbol}</td><td>{EXIT_LABEL[x.reason] ?? x.reason}{x.stale ? ' (no price that day)' : ''}</td>
                  <td className="tm-right">{x.qty}</td><td className="tm-right">{inrText(x.price)}</td><td className="tm-right">{inrText(x.proceeds)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <h4>Picks held back</h4>
      {d.blocks.length === 0 ? <p className="tm-dim">Nothing was held back.</p> : (
        <div className="tm-table-wrap" tabIndex={0} role="region" aria-label="Table, scroll sideways to see more">
          <table className="tm-table" data-testid="paper-obs-blocks">
            <thead><tr><th>Day</th><th>Stock</th><th>Who held it back</th><th>Stored reason</th></tr></thead>
            <tbody>
              {d.blocks.map((b) => (
                <tr key={`${b.date}-${b.seq}`}>
                  <td>{b.date}</td><td>{b.symbol}</td>
                  <td>{CAUSE_LABEL[b.cause]}{b.cause_recorded ? '' : ' *'}</td>
                  <td className="tm-wrap">{b.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {d.blocks.some((b) => !b.cause_recorded) && <p className="tm-dim">* worked out from the stored reason text.</p>}
        </div>
      )}

      <h4>Holdings at the last stored day</h4>
      {lastHoldings ? (
        <p data-testid="paper-obs-holdings">
          {lastHoldings.date}: {lastHoldings.positions.map((h) => `${h.symbol} ${h.qty} shares (${inrText(h.value)})`).join(', ')}
        </p>
      ) : <p className="tm-dim">No open holdings at the end.</p>}
      <p className="tm-dim">Holdings are stored for {d.holdings.length} day(s).</p>

      {d.brain_days_recorded && d.brain_days.length > 0 && (
        <p className="tm-dim">The Brain's stored day is recorded for {d.brain_days.length} day(s) (banner, approved and held-back ideas).</p>
      )}
      {d.not_applied.length > 0 && (
        <>
          <h4>App rules this simulation did not apply</h4>
          <ul>{d.not_applied.map((x) => <li key={x}>{x}</li>)}</ul>
        </>
      )}
    </div>
  )
}

function TraceView({ runId, fillId }: { runId: number; fillId: number }) {
  const q = useQuery({ queryKey: ['paper-trace', runId, fillId], queryFn: () => api.paperFillTrace(runId, fillId) })
  const t = q.data
  return (
    <Card title="Trace of one buy" sub="From the buy back to the decision, the model, the policy and where the decision came from">
      <QueryNotice q={q} what="this trace" notFound="This buy is not in the selected run." />
      {t && (
        <dl className="tm-dl" data-testid="paper-obs-trace">
          <dt>Buy</dt><dd>{t.fill.date} · {t.fill.symbol} · {t.fill.qty} shares at {inrText(t.fill.price)}</dd>
          <dt>Portfolio</dt><dd>{t.portfolio.persona_key} ({t.portfolio.setup_key})</dd>
          <dt>Decided by</dt><dd>{t.decided_by ? DECIDED_BY_LABEL[t.decided_by] : NOT_RECORDED}</dd>
          {t.horizon_record && (
            <><dt>Recommendation record</dt><dd>#{t.horizon_record.id}: {t.horizon_record.decision} on {t.horizon_record.session_date} ({t.horizon_record.horizon_days}-day)</dd></>
          )}
          {t.rule_ref && <><dt>Rule</dt><dd>{t.rule_ref}</dd></>}
          <dt>Prediction id</dt><dd>{orNotRecorded(t.prediction_id)}</dd>
          <dt>Where it came from</dt><dd>{t.provenance ? (PROVENANCE_LABEL[t.provenance] ?? t.provenance) : NOT_RECORDED}</dd>
          <dt>Model</dt><dd>{t.model.version ? `${orNotRecorded(t.model.name)} · version ${t.model.version}` : NOT_RECORDED}</dd>
          <dt>Policy version</dt><dd>{t.policy_version}{t.policy_version_recorded ? '' : ' (rule version)'}</dd>
          {t.brain_day && <><dt>The Brain that day</dt><dd>{t.brain_day.date}: {t.brain_day.banner ?? NOT_RECORDED}{t.brain_day.approved_entry ? ' · approved this stock' : ''}</dd></>}
        </dl>
      )}
    </Card>
  )
}
