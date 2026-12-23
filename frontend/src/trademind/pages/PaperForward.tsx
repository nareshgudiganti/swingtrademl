// Daily forward observation (#284): the Today, Journal and Checks tabs of the Paper Observatory. Owner only.
// The one write is the review note on a day. Simulated paper portfolios only: never real money.
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api } from '../../api/client'
import { Card } from '../ui'
import { PositionTrailCard } from '../PaperPositionTrail'
import { QueryNotice } from '../PageState'
import { RuleLabels } from '../PaperRuleLabels'
import { EXIT_LABEL, inrText, pctText } from '../paperObservatory'
import {
  CHECK_LABEL, FORWARD_CAVEATS, REVIEW_LABEL, STATUS_LABEL, evidenceText, horizonCaveat, reasonText, scopeLabel,
  type ForwardCheck, type ForwardDay, type ForwardReview, type ForwardToday, type ReviewStatus,
} from '../paperForward'

function Table({ head, rows, empty, testid }: { head: string[]; rows: (string | number)[][]; empty: string; testid?: string }) {
  if (rows.length === 0) return <p className="tm-dim">{empty}</p>
  return (
    <div className="tm-table-wrap" tabIndex={0} role="region" aria-label="Table, scroll sideways to see more">
      <table className="tm-table" data-testid={testid}>
        <thead><tr>{head.map((h) => <th key={h}>{h}</th>)}</tr></thead>
        <tbody>{rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} className="tm-wrap">{c}</td>)}</tr>)}</tbody>
      </table>
    </div>
  )
}

const checkRows = (checks: ForwardCheck[]) =>
  checks.map((c) => [
    ...(c.session_date ? [c.session_date] : []),
    CHECK_LABEL[c.name] ?? c.name,
    c.passed === false || c.passed === undefined ? 'Failed' : 'Passed',
    c.expected,
    c.actual,
  ])

export function TodayTab({ runKey }: { runKey: string }) {
  const q = useQuery({ queryKey: ['paper-today', runKey], queryFn: () => api.paperToday(runKey) })
  return (
    <>
      <QueryNotice q={q} what="today's observation" notFound="This observation is not stored." />
      {q.data && <TodayView t={q.data} />}
    </>
  )
}

export function TodayView({ t }: { t: ForwardToday }) {
  const b = t.benchmark
  const part = (key: 'data' | 'model' | 'brain') => {
    const a = t.availability?.[key]
    return a ? `${a.ok ? 'Yes' : 'No'} (${a.detail})` : 'Not known'
  }
  return (
    <>
      <Card title={t.observation_day > t.planned_sessions ? `Day ${t.observation_day} · formal ${t.planned_sessions}-day evaluation complete, daily monitoring continues` : `Day ${t.observation_day} of ${t.planned_sessions}`} sub={`Started ${t.start_session} · model ${t.model} · ${t.stocks} stocks`}>
        {t.provisional && <p className="tm-warn" data-testid="paper-today-provisional">Provisional: too few days to judge anything yet.</p>}
        <dl className="tm-dl" data-testid="paper-today-status">
          <dt>Last day worked on</dt>
          <dd>{t.last_job ? `${t.last_job.session_date}: ${STATUS_LABEL[t.last_job.status] ?? t.last_job.status}${t.last_job.reason ? ` (${t.last_job.reason})` : ''}` : 'No day has run yet'}</dd>
          <dt>Figures are as of</dt><dd>{t.figures_as_of ?? 'No finished day yet'}</dd>
          <dt>Latest closed trading day</dt><dd>{t.latest_closed_session ?? 'Not known'}</dd>
          <dt>Days still to do</dt><dd data-testid="paper-today-pending">{t.pending_days?.length ? `${t.pending_days.length} (${t.pending_days.slice(0, 5).join(', ')}${t.pending_days.length > 5 ? ', …' : ''})` : 'None'}</dd>
          <dt>Days done late</dt><dd>{t.late_days}</dd>
          <dt>Prices there</dt><dd>{part('data')}</dd>
          <dt>Model scores there</dt><dd>{part('model')}</dd>
          <dt>Brain ran</dt><dd>{part('brain')}</dd>
          <dt>Market mode</dt><dd>{t.market_mode ? `${t.market_mode} (${t.mode_source})` : 'Unknown'}</dd>
          <dt>Days you have not reviewed</dt><dd>{t.unreviewed_days.length}</dd>
          <dt>Scheduled</dt><dd>{t.active ? 'Active' : 'Stopped'}</dd>
        </dl>
      </Card>

      <Card title="About this observation" sub="Fixed when it started">
        <dl className="tm-dl" data-testid="paper-today-about">
          <dt>Model</dt><dd>{t.model}</dd>
          <dt>Stocks</dt>
          <dd data-testid="paper-today-coverage">{t.coverage
            ? `${t.coverage.declared} declared · ${t.coverage.eligible} eligible (fixed at the start, the same for every portfolio)`
            : `${t.stocks} stocks, fixed at the start`}</dd>
          {t.coverage && (<>
            <dt>Scored on the latest day</dt>
            <dd>{t.coverage.scored_latest === null ? 'No finished day yet' : `${t.coverage.scored_latest} of ${t.coverage.eligible} eligible (${pctText(t.coverage.eligible_coverage ?? 0, 0)}) · ${pctText(t.coverage.overall_coverage ?? 0, 0)} of all ${t.coverage.declared} declared`}</dd>
            {t.coverage.missing_eligible_scores.length > 0 && (<>
              <dt>Eligible, but no score</dt><dd>{t.coverage.missing_eligible_scores.join(', ')} (a data-quality gap; the stock stays in)</dd>
            </>)}
          </>)}
          <dt>Trading plan</dt>
          <dd>{t.plan ? `${t.plan.version}: sell at +${pctText(t.plan.target, 0)}, stop at -${pctText(t.plan.stop, 0)}${t.plan.half_out ? `, half out at +${pctText(t.plan.half_out, 0)}` : ''}, at most ${t.plan.horizon_sessions} trading days` : 'Not recorded'}</dd>
          <dt>Costs</dt><dd>The app's usual trading charges and slippage</dd>
          <dt>Length</dt><dd>{t.planned_sessions} trading days from {t.start_session}</dd>
          <dt>Evidence so far</dt>
          <dd data-testid="paper-today-evidence">{t.evidence
            ? `${t.evidence.genuine_complete} genuine and complete · ${t.evidence.genuine_incomplete} genuine with missing inputs · ${t.evidence.reconstructed} rebuilt afterwards (not genuine)`
            : 'Not known'}</dd>
        </dl>
      </Card>

      <RuleLabels rules={t.rules} />

      {t.coverage && t.coverage.not_eligible.length > 0 && (
        <Card title={`Declared stocks not traded: ${t.coverage.not_eligible.length}`} sub="Kept visible. They have no model score, so no portfolio can use them">
          <p data-testid="paper-today-not-eligible">{t.coverage.not_eligible.map((n) => n.symbol).join(', ')}</p>
          <p>{t.coverage.not_eligible[0]?.reason}.</p>
        </Card>
      )}

      {t.split_warnings.length > 0 && (
        <Card title="A share split or bonus is suspected" sub="Figures marked * include a price jump that may not be a real gain or loss">
          {t.split_warnings.map((w) => (
            <p key={w.date} className="tm-warn" data-testid="paper-today-split">
              {w.date}: {w.stocks}. Portfolios affected: {w.portfolios.join(', ') || 'none'}.
            </p>
          ))}
        </Card>
      )}

      <Card title="The three groups and the market" sub="Average of the ₹1 lakh, ₹5 lakh and ₹10 lakh paper portfolios">
        <Table testid="paper-today-groups" empty="No finished day yet."
          head={['Group', 'That day', 'Since start', 'Open trades', 'Finished trades']}
          rows={t.figures_as_of ? [
            ...t.groups.map((g) => [g.split_affected ? `${g.label} *` : g.label, pctText(g.day_return), pctText(g.total_return), g.open_trades, g.completed_trades]),
            ...(b.available ? [
              [`${b.symbol} (market)`, pctText(b.day_return), pctText(b.total_return), '—', '—'],
              [`${b.symbol} after an assumed ${pctText(b.assumed_cost, 1)} cost`, '—', pctText(b.total_return_after_cost), '—', '—'],
            ] : []),
          ] : []} />
        {!b.available && <p className="tm-dim" data-testid="paper-today-nobench">Market comparison not available. {b.note}</p>}
        {[...FORWARD_CAVEATS, horizonCaveat(t.prediction_horizon_days, t.holding_sessions)]
          .filter(Boolean).map((c) => <p key={c} className="tm-dim">{c}</p>)}
      </Card>

      <Card title="Each paper portfolio">
        <Table testid="paper-today-portfolios" empty="No finished day yet."
          head={['Portfolio', 'Group', 'Starting money', 'Value', 'Cash', 'That day', 'Since start', 'Open', 'Finished']}
          rows={t.portfolios.map((p) => [
            `${p.persona_key}${p.counts_in_comparison ? '' : ' (software check only)'}${p.split_affected ? ' *' : ''}`,
            t.groups.find((g) => g.policy === p.policy)?.label ?? p.policy,
            inrText(p.balance_inr), inrText(p.equity), inrText(p.cash), pctText(p.day_return), pctText(p.total_return),
            p.open_trades, p.completed_trades,
          ])} />
      </Card>

      <Card title="Checks that failed that day" sub="A loss is never a failed check">
        <Table testid="paper-today-failed" empty="No failed checks."
          head={['Day', 'Check', 'Result', 'Expected', 'Found']} rows={checkRows(t.failed_checks)} />
      </Card>
    </>
  )
}

export function JournalTab({ runKey }: { runKey: string }) {
  const [picked, setPicked] = useState<string | null>(null)
  const days = useQuery({ queryKey: ['paper-days', runKey], queryFn: () => api.paperDays(runKey) })
  const chosen = picked ?? days.data?.days[0]?.date ?? null
  const day = useQuery({
    queryKey: ['paper-day', runKey, chosen],
    queryFn: () => api.paperDay(runKey, chosen as string),
    enabled: chosen !== null,
  })
  return (
    <>
      <Card title="Daily journal" sub="Pick a day">
        <QueryNotice q={days} what="the days" />
        {days.data && days.data.days.length === 0 && <p className="tm-dim">No day has run yet.</p>}
        <div className="tm-toolbar">
          <label className="tm-pos-pick">Day{' '}
            <select className="tm-select tm-pos-select" data-testid="paper-journal-day" value={chosen ?? ''} onChange={(e) => setPicked(e.target.value)}>
              {days.data?.days.map((d) => (
                <option key={d.date} value={d.date}>
                  {d.date} · {STATUS_LABEL[d.status] ?? d.status}{d.inputs_complete === false ? ' · inputs missing' : ''} · {REVIEW_LABEL[d.review_status]}
                  {d.failed_checks ? ` · ${d.failed_checks} failed check(s)` : ''}
                </option>
              ))}
            </select>
          </label>
        </div>
      </Card>
      {chosen && <QueryNotice q={day} what="this day" notFound="This day is not stored." />}
      {day.data && <DayView key={`${runKey}-${day.data.date}`} runKey={runKey} d={day.data} />}
      <PositionTrailCard runKey={runKey} />
    </>
  )
}

export function DayView({ runKey, d }: { runKey: string; d: ForwardDay }) {
  return (
    <>
      <ReviewCard runKey={runKey} session={d.date} review={d.review} />
      <Card title={`${d.date}: ${STATUS_LABEL[d.status] ?? d.status}`} sub={`${evidenceText(d.status, d.data?.inputs_complete)} · ${d.reason || 'No problem recorded'} · market mode ${d.market_mode ?? 'unknown'}`}>
        <h4>Bought</h4>
        <Table empty="Nothing was bought." head={['Portfolio', 'Stock', 'Shares', 'Price', 'Cost with charges']}
          rows={d.opened.map((x) => [x.portfolio, x.symbol, x.qty, inrText(x.price), inrText(x.cost)])} />
        <h4>Sold</h4>
        <Table empty="Nothing was sold." head={['Portfolio', 'Stock', 'Why', 'Shares', 'Price', 'Money back']}
          rows={d.closed.map((x) => [x.portfolio, x.symbol, EXIT_LABEL[x.reason] ?? x.reason, x.qty, inrText(x.price), inrText(x.proceeds)])} />
        <h4>Held back</h4>
        <Table empty="Nothing was held back." head={['Portfolio', 'Stock', 'Stored reason']}
          rows={d.held_back.map((x) => [x.portfolio, x.symbol, reasonText(x.reason)])} />
        <h4>Picks made at this day's close</h4>
        <Table testid="paper-journal-decisions" empty="No picks." head={['Group', 'Stock', 'Score', 'Held back because']}
          rows={d.decisions.map((x) => [scopeLabel(x.scope), x.symbol, x.score.toFixed(3), reasonText(x.block_reason)])} />
        <h4>Portfolio values</h4>
        <Table empty="No values: the day did not finish." head={['Portfolio', 'Value', 'Cash', 'Change that day']}
          rows={d.portfolios.map((p) => [p.persona_key, inrText(p.equity), inrText(p.cash), pctText(p.day_return)])} />
        <h4>Checks</h4>
        <Table empty="No checks stored." head={['Check', 'Result', 'Expected', 'Found']} rows={checkRows(d.checks)} />
      </Card>
    </>
  )
}

function ReviewCard({ runKey, session, review }: { runKey: string; session: string; review: ForwardReview }) {
  const [draft, setDraft] = useState<ForwardReview>(review)
  const client = useQueryClient()
  const save = useMutation({
    mutationFn: () => api.paperSaveReview(runKey, session, draft),
    onSuccess: () => {
      for (const key of ['paper-today', 'paper-days', 'paper-day']) client.invalidateQueries({ queryKey: [key, runKey] })
    },
  })
  return (
    <Card title="Your review" sub="The only thing this page saves">
      <div className="tm-toolbar">
        <label>Status{' '}
          <select className="tm-select" data-testid="paper-review-status" value={draft.status}
            onChange={(e) => setDraft({ ...draft, status: e.target.value as ReviewStatus })}>
            {Object.entries(REVIEW_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        <label>Issue link or number{' '}
          <input className="tm-select" value={draft.issue_ref} maxLength={128}
            onChange={(e) => setDraft({ ...draft, issue_ref: e.target.value })} />
        </label>
      </div>
      <label>Comment
        <textarea className="tm-select" style={{ width: '100%', minHeight: 70 }} value={draft.comment} maxLength={2000}
          onChange={(e) => setDraft({ ...draft, comment: e.target.value })} />
      </label>
      <button type="button" className="tm-link" data-testid="paper-review-save" disabled={save.isPending} onClick={() => save.mutate()}>
        Save review
      </button>
      {save.isSuccess && <span className="tm-dim"> Saved.</span>}
      {save.isError && <span className="tm-warn"> Could not save. Try again.</span>}
    </Card>
  )
}

export function ChecksTab({ runKey }: { runKey: string }) {
  const q = useQuery({ queryKey: ['paper-checks', runKey], queryFn: () => api.paperChecks(runKey) })
  return (
    <Card title="Checks" sub="Newest day first. They test the software and data, never whether money was made">
      <QueryNotice q={q} what="the checks" />
      {q.data && <Table testid="paper-checks" empty="No checks stored." head={['Day', 'Check', 'Result', 'Expected', 'Found']} rows={checkRows(q.data.checks)} />}
    </Card>
  )
}
