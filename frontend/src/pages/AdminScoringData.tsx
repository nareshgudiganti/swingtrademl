// Admin > Models: how many stocks each model really scored, and how fresh each data source is. Read only.
// Shows what GET /ops/scoring-coverage and GET /ops/data-freshness (#845) send, in their own words: nothing is worked
// out here. Each read fails on its own ("not available") so the model list above never disappears with it.

import { useEffect, useState } from 'react'

import { Loading } from '../components/Loading'
import type { AdminCall } from './AdminModules'

export type CoverageModel = {
  model: string
  tier: string
  intended: number
  scored: number
  stale: number
  missing: number
  coverage: number | null
  latest_scoring_at: string | null
  latest_scored_session: string | null
}
export type ScoringCoverage = {
  session: string
  totals: { intended: number; scored: number; stale: number; missing: number; coverage: number | null }
  models: CoverageModel[]
  brain_nightly: { ideas_decided: number; with_model_score: number; without_model_score: number; note: string } | null
  note: string
}
export type FreshnessSource = {
  key: string
  label: string
  state: string
  latest: string | null
  expected: string | null
  trading_days_behind: number | null
  publishes: string
  detail: string
}
export type DataFreshness = { sources: FreshnessSource[]; needs_a_look: string[] }

const STATE_TEXT: Record<string, string> = {
  ok: 'Up to date',
  ok_quiet: 'OK (nothing new)',
  expected_lag: 'Behind, but not due yet (normal)',
  stale: 'Late: needs a look',
  incomplete: 'Partly missing: needs a look',
  unavailable: 'Nothing stored: needs a look',
}
const pct = (v: number | null) => (v == null ? 'not available' : `${Math.round(v * 100)}%`)
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' }) + ' IST' : 'not available')

export function ScoringDataView({ coverage, freshness }: { coverage: ScoringCoverage | null; freshness: DataFreshness | null }) {
  return (
    <div data-testid="scoring-data">
      <h3>How many stocks each model scored</h3>
      {coverage === null ? (
        <p>Not available right now.</p>
      ) : (
        <>
          <p>
            Session {coverage.session}: {coverage.totals.scored} of {coverage.totals.intended} intended stock scores are in ({pct(coverage.totals.coverage)}); {coverage.totals.stale} are old and{' '}
            {coverage.totals.missing} are missing.
          </p>
          <ul>
            {coverage.models.map((m) => (
              <li key={m.model}>
                <strong>{m.model}</strong>: {m.scored} of {m.intended} scored ({pct(m.coverage)}), {m.stale} old, {m.missing} missing. Last scored {when(m.latest_scoring_at)}.
              </li>
            ))}
          </ul>
          {coverage.brain_nightly && (
            <p>
              Brain last night: {coverage.brain_nightly.with_model_score} of {coverage.brain_nightly.ideas_decided} ideas had a model score. {coverage.brain_nightly.note}
            </p>
          )}
          <p>{coverage.note}</p>
        </>
      )}
      <h3>How fresh each data source is</h3>
      {freshness === null ? (
        <p>Not available right now.</p>
      ) : (
        <>
          <p>{freshness.needs_a_look.length === 0 ? 'Every source is where it should be.' : `Needs a look: ${freshness.needs_a_look.join(', ')}.`}</p>
          <ul>
            {freshness.sources.map((s) => (
              <li key={s.key}>
                <strong>{s.label}</strong>: {STATE_TEXT[s.state] ?? s.state}. Newest {s.latest ?? 'not available'}
                {s.trading_days_behind ? `, ${s.trading_days_behind} trading day(s) behind` : ''}. {s.detail} <span>({s.publishes})</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  )
}

export default function AdminScoringData({ call }: { call: AdminCall }) {
  const [state, setState] = useState<{ coverage: ScoringCoverage | null; freshness: DataFreshness | null } | null>(null)
  useEffect(() => {
    let live = true
    Promise.all([
      call<ScoringCoverage>('/ops/scoring-coverage').catch(() => null),
      call<DataFreshness>('/ops/data-freshness').catch(() => null),
    ]).then(([coverage, freshness]) => live && setState({ coverage, freshness }))
    return () => {
      live = false
    }
  }, [call])
  if (state === null) return <Loading label="Loading scoring and data checks…" />
  return <ScoringDataView coverage={state.coverage} freshness={state.freshness} />
}
