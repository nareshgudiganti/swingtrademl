// "How my saved ideas turned out": a historical, read-only look at the stocks this person saved. Each row says what
// was RECORDED after it was saved (target hit, stop hit, time ran out, incomplete data, or "Not finished yet") by the
// app's own plan rule, and keeps the evidence from the day it was saved. It never says why (#309) and never makes up
// an outcome. Display only: nothing here trades. The words come from the server.
import { useQuery } from '@tanstack/react-query'

import { api } from '../api/client'
import type { SavedIdeaEvidence, SavedIdeaOutcome, SavedIdeaOutcomeKind, SavedIdeaOutcomes } from '../api/types'
import { QueryNotice } from './PageState'

const KINDS: SavedIdeaOutcomeKind[] = ['target_hit', 'stop_hit', 'time_expired', 'incomplete', 'pending']
const SHORT: Record<SavedIdeaOutcomeKind, string> = {
  target_hit: 'Target hit',
  stop_hit: 'Stop hit',
  time_expired: 'Time ran out',
  incomplete: 'Incomplete data',
  pending: 'Not finished yet',
}

const day = (iso: string | null) =>
  iso ? new Date(`${iso}T00:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' }) : '—'
const pct = (n: number | null) => (n === null ? '—' : `${n > 0 ? '+' : n < 0 ? '−' : ''}${Math.abs(n).toFixed(1)}%`)

/** The advice that was out when the idea was saved, in its own stored plan. Never today's plan. */
export function evidenceText(e: SavedIdeaEvidence): string {
  if (!e.found) return e.reason ?? 'Nothing was recommended when it was saved.'
  const parts: string[] = []
  if (e.brain) {
    const p = e.brain.plan
    const plan = [p.target != null ? `target ₹${p.target}` : null, p.stop != null ? `stop ₹${p.stop}` : null, p.horizon_days ? `${p.horizon_days} days` : null]
      .filter(Boolean)
      .join(', ')
    const label = e.brain.research_experiment ? 'a research experiment, not a recommendation' : e.brain.word
    parts.push(`Brain idea (${label}${e.brain.score != null ? `, score ${Math.round(e.brain.score * 100)}` : ''}) published ${day(e.brain.published_at?.slice(0, 10) ?? null)}${plan ? `; its plan: ${plan}` : ''}`)
  }
  if (e.signal) {
    const p = e.signal.plan
    const plan = [p.target != null ? `target ₹${p.target}` : null, p.stop != null ? `stop ₹${p.stop}` : null].filter(Boolean).join(', ')
    parts.push(`${e.signal.type} signal published ${day(e.signal.published_at?.slice(0, 10) ?? null)}${plan ? `; its plan: ${plan}` : ''}`)
  }
  return parts.join('. ')
}

function Row({ r }: { r: SavedIdeaOutcome }) {
  const finished = r.outcome === 'target_hit' || r.outcome === 'stop_hit' || r.outcome === 'time_expired'
  return (
    <tr data-testid="saved-idea-row" data-outcome={r.outcome}>
      <td data-label="Stock">
        <b>{r.symbol}</b>
        {r.name && <span className="tm-dim tmn-small tmn-w2-sub">{r.name}</span>}
        {r.removed_on && <span className="tm-dim tmn-small tmn-w2-sub">removed {day(r.removed_on)}</span>}
      </td>
      <td className="tm-dim" data-label="Saved">{day(r.saved_on)}</td>
      <td data-label="What was recorded">
        <b>{SHORT[r.outcome] ?? r.label}</b>
        {finished && r.resolved_on && (
          <span className="tm-dim tmn-small tmn-w2-sub">
            day {r.day_number}, {day(r.resolved_on)}
          </span>
        )}
        {r.detail && <span className="tm-dim tmn-small tmn-w2-sub">{r.detail}</span>}
      </td>
      <td data-label="Return">{pct(r.return_pct)}{r.outcome === 'pending' && r.return_pct !== null && <span className="tm-dim tmn-small tmn-w2-sub">so far</span>}</td>
      <td className="tmn-small" data-label="When you saved it" data-testid="saved-idea-evidence">{evidenceText(r.evidence_at_save)}</td>
    </tr>
  )
}

/** The label the owner asked for (#853): what these outcomes are, and that they are not mixed with simulated ones. */
export const HISTORICAL_LABEL =
  'These are historical research outcomes, worked out from daily closing prices. They are not validated predictions. They are kept apart from any synthetic or simulated evidence, which is never counted here.'

export function SavedIdeaOutcomesView({ data }: { data: SavedIdeaOutcomes }) {
  const g = data.grading_rule
  return (
    <>
      <p className="tmn-small" data-testid="saved-idea-label">{HISTORICAL_LABEL}</p>
      <p className="tm-dim tmn-small" data-testid="saved-idea-counts">
        {KINDS.map((k) => `${SHORT[k]}: ${data.counts[k] ?? 0}`).join(' · ')}
      </p>
      {data.items.length === 0 ? (
        <p className="tm-dim tmn-w2-empty" data-state="empty">You have not saved any ideas yet.</p>
      ) : (
        <div className="tmn-w2-tablebox tmn-saved-box" role="region" aria-label="Table, scroll sideways to see more" tabIndex={0}>
          <table className="tmn-w2-table tmn-saved-table" data-testid="saved-idea-table">
            <thead>
              <tr>
                <th>Stock</th>
                <th>Saved</th>
                <th>What was recorded</th>
                <th>Return</th>
                <th>When you saved it</th>
              </tr>
            </thead>
            <tbody>{data.items.map((r) => <Row key={`${r.symbol}-${r.saved_on}`} r={r} />)}</tbody>
          </table>
        </div>
      )}
      <p className="tm-dim tmn-small" data-testid="saved-idea-rule">
        Read by the app’s plan on the stored closing prices: a {Math.abs(g.stop_pct)}% fall is a stop, a +{g.target_pct}% rise is a
        target, and day {g.horizon_days} is when time runs out. {data.note}
      </p>
    </>
  )
}

/** The card on My Watchlist. A server without this route shows nothing at all. */
export default function SavedIdeaOutcomesCard() {
  const q = useQuery({ queryKey: ['myWatchlistOutcomes'], queryFn: api.myWatchlistOutcomes, retry: false })
  if (q.isError) return null
  return (
    <section className="tmn-card tmn-w2-pad" aria-label="How my saved ideas turned out" data-testid="saved-ideas">
      <h3 className="tmn-w2-h1">How my saved ideas turned out</h3>
      {q.data === undefined ? <QueryNotice q={q} what="your saved ideas" /> : <SavedIdeaOutcomesView data={q.data} />}
    </section>
  )
}
