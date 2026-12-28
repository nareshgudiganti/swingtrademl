// The shared stock intelligence panels (#390 S6-A): one stock page section (Stock Details) and one list section
// (Daily Scan, Discover). Display only: every number and word comes from the shared read (api.stockIntelligence*),
// nothing is scored or merged here. 5-day, 10-day and 15-day answers stay separate. Owner-only today: a 403 means
// "not available to you" and the panel renders nothing, so the page keeps its old view.

import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'

import { api } from '../api/client'
import type {
  IntelHorizon,
  IntelHorizonDetail,
  IntelRecord,
  LifecycleState,
  StockIntelligenceCollection,
  StockIntelligenceDetail,
  StockIntelligenceRow,
} from '../api/stockIntelligence'
import { EVIDENCE_TEXT, INTEL_HORIZONS, LIFECYCLE_TEXT, horizonTitle, isNotAvailable, provenanceLines, recordBadge } from './intelLabels'
import { ScoreChart } from './ScoreChart'
import { scorePoints } from './scoreText'
import { newestSavedScore, ProfileStates, RECORD_SESSIONS, StockDataChecks } from './StockDataChecks'
import { StockProfileContext } from './StockProfileContext'
import { CorporateActionsBlock, FlowsBlock } from './StockProfileFlows'

export type IntelResult<T> = { state: 'ok'; data: T } | { state: 'unavailable' }

/** One collection request. A 403/401 becomes "unavailable" (keep the old view); other errors still throw. */
export async function fetchIntelCollection(
  limit = 100,
  symbols?: string[],
): Promise<IntelResult<StockIntelligenceCollection>> {
  try {
    // With symbols (a page's own list, max 200) the read returns exactly those stocks; otherwise the latest page.
    const q = symbols && symbols.length ? { symbol: symbols.slice(0, 200), limit: 200 } : { limit }
    return { state: 'ok', data: await api.stockIntelligenceList(q) }
  } catch (err) {
    if (isNotAvailable(err)) return { state: 'unavailable' }
    throw err
  }
}

// Entries per list: the server's most, as in the dated list on the Research history tab. A shorter read could miss a saved
// score that the dated list shows (#1252). The chart still draws the newest 30.
const READ_ITEMS = 120
const CHART_ITEMS = 30

/** Resolve the symbol, then read the bounded detail. Two requests for one stock page. A page that already holds the
 *  stock's permanent id (from the brain's decision, which members can read) passes it, and the resolve call (a
 *  route members cannot use) is skipped. */
export async function fetchIntelDetail(
  symbol: string,
  knownSecurityId?: number | null,
): Promise<IntelResult<StockIntelligenceDetail> | null> {
  try {
    const security_id = knownSecurityId ?? (await api.stockIntelligenceResolve(symbol)).security_id
    return { state: 'ok', data: await api.stockIntelligence(security_id, { days: RECORD_SESSIONS, limit: READ_ITEMS }) }
  } catch (err) {
    if (isNotAvailable(err)) return { state: 'unavailable' }
    if ((err as { status?: unknown } | null)?.status === 404) return null
    throw err
  }
}

const shortDate = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })

/** The words for one record: label, badge, evidence, lifecycle. Never says "buy" unless the record is actionable. */
function RecordLines({ r }: { r: IntelRecord }) {
  const state: LifecycleState | undefined = r.lifecycle?.state
  const pts = scorePoints(r.score)
  return (
    <>
      <p style={{ margin: '0.2rem 0' }} data-testid="intel-label">
        {r.label}
      </p>
      <p className="tm-dim" style={{ margin: '0.2rem 0' }} data-testid="intel-badge">
        {recordBadge(r)}
      </p>
      <p className="tm-dim" style={{ margin: '0.2rem 0' }} data-testid="intel-provenance">
        {provenanceLines(r).map((line) => (
          <span key={line} style={{ display: 'block' }}>
            {line}
          </span>
        ))}
      </p>
      <p className="tm-dim" style={{ margin: '0.2rem 0' }}>
        {pts != null ? `Model score ${pts} out of 100 (a ranking number, not a chance of profit). ` : 'No score. '}
        {EVIDENCE_TEXT[r.evidence_status]}
        {state ? ` · ${LIFECYCLE_TEXT[state]}` : ''}
      </p>
      {r.research_note && (
        <p className="tm-dim" style={{ margin: '0.2rem 0' }}>
          {r.research_note}
        </p>
      )}
    </>
  )
}

/** End a label with exactly one full stop: server labels may already carry one. */
const sentence = (label: string) => (/[.!?]$/.test(label.trim()) ? label.trim() : `${label.trim()}.`)

function HorizonSection({ h, d, owner }: { h: IntelHorizon; d: IntelHorizonDetail | undefined; owner: boolean }) {
  const cut = d?.truncated || [d?.score_history, d?.brain_history, d?.record_history].some((l) => (l?.length ?? 0) > CHART_ITEMS)
  return (
    <section data-testid={`intel-h${h}`} style={{ margin: '0.7rem 0' }}>
      <h4 style={{ margin: 0 }}>{horizonTitle(h)} view</h4>
      {!d ? (
        <p className="tm-dim">Not available to you.</p>
      ) : d.status === 'no_record' || !d.latest ? (
        <p className="tm-dim" data-testid="intel-no-record">
          {d.note ?? `No ${horizonTitle(h)} answer is on record for this stock.`}
        </p>
      ) : (
        <>
          <p className="tm-dim" style={{ margin: '0.2rem 0' }}>
            Latest check: {shortDate(d.latest.session_date)}
            {d.latest_is_latest_session ? '' : ' (older than the latest trading day)'}
          </p>
          <RecordLines r={d.latest} />
          <ScoreChart
            horizonLabel={horizonTitle(h)}
            scores={(d.score_history ?? []).slice(0, CHART_ITEMS)}
            brain={d.brain_history?.slice(0, CHART_ITEMS)}
            brainShown={owner}
          />
          {cut && <p className="tm-dim">Only the most recent days are shown.</p>}
        </>
      )}
      {d?.brain_latest && (
        <p className="tm-dim" style={{ margin: '0.2rem 0' }} data-testid="intel-brain">
          Brain’s own assessment: {sentence(d.brain_latest.label)} {recordBadge({ actionable: false, research_only: d.research_only, evidence_status: d.brain_latest.evidence_status, stale: d.brain_latest.stale, session_date: d.brain_latest.session_date ?? undefined })}
          {d.brain_latest.research_note ? ` ${d.brain_latest.research_note}` : ''}
        </p>
      )}
    </section>
  )
}

/** Presentational: the whole profile for one stock. */
export function IntelDetailView({ detail }: { detail: StockIntelligenceDetail }) {
  return (
    <div data-testid="intel-detail">
      {INTEL_HORIZONS.map((h) => {
        // A horizon the reader may not see (members get 5-day only) is left out, not shown as empty.
        if (detail.audience === 'member' && !detail.horizons[String(h) as '5']) return null
        return <HorizonSection key={h} h={h} d={detail.horizons[String(h) as '5']} owner={detail.audience === 'owner'} />
      })}
      <ProfileStates
        states={detail.states}
        latestBar={detail.context.latest_bar_date}
        score={detail.horizons['5']?.latest?.score}
        scoreGap={detail.audience === 'owner' ? detail.data_checks?.score_gap : null}
        savedScore={newestSavedScore(detail)}
        member={detail.audience !== 'owner'}
        showCoverage={!detail.data_checks?.eligibility}
      />
      <StockProfileContext market={detail.market_context} sector={detail.sector} />
      {(detail.audience === 'owner' || detail.data_checks?.audience === 'member') && <StockDataChecks checks={detail.data_checks} />}
      {detail.context.state === 'stale' && (
        <p className="tm-dim">Prices for this stock are out of date, so treat the readings with care.</p>
      )}
      <CorporateActionsBlock ca={detail.corporate_actions} />
      <FlowsBlock flows={detail.flows} />
      <details>
        <summary>About this data</summary>
        <ul>
          {detail.limitations.map((l) => (
            <li key={l}>{l}</li>
          ))}
        </ul>
      </details>
    </div>
  )
}

/** Stock Details section. Renders nothing when the read is not available to this account. */
export function StockIntelPanel({ symbol, securityId }: { symbol: string; securityId?: number | null }) {
  const q = useQuery({
    queryKey: ['stockIntelDetail', symbol.toUpperCase()],
    queryFn: () => fetchIntelDetail(symbol, securityId),
    enabled: !!symbol,
    retry: false,
    staleTime: 60_000,
  })
  const res = q.data
  if (!res || res.state === 'unavailable') return null
  return (
    <div className="tm-card" style={{ marginTop: '0.9rem', padding: '0.9rem' }} data-testid="stock-intel-panel">
      <h3 style={{ marginTop: 0 }}>What each model horizon says</h3>
      <p className="tm-dim" style={{ marginTop: 0 }}>
        {INTEL_HORIZONS.map(horizonTitle).join(', ')} answers are kept apart. Nothing here is advice unless it says Recommendation.
      </p>
      <IntelDetailView detail={res.data} />
    </div>
  )
}

function cell(row: StockIntelligenceRow, h: IntelHorizon): string {
  const d = row.horizons[String(h) as '5']
  if (!d) return ''
  if (d.status === 'no_record' || !d.latest) return `No ${horizonTitle(h)} answer`
  const r = d.latest
  const pts = scorePoints(r.score)
  return `${r.label}${pts != null ? ` · score ${pts}` : ''} · ${recordBadge(r)}`
}

const STATE_FILTERS: Array<LifecycleState | ''> = ['', 'in_progress', 'completed', 'outcome_recorded']

/** The symbol a row is shown (and linked) under: today's symbol when the server sent one, else the row's own. On the
 *  day a stock is renamed the row's own symbol is still the old one; the lists must name it as the Stock page does. */
export function rowSymbol(identity: { symbol: string | null; current_symbol?: string | null }): string {
  return identity.current_symbol ?? identity.symbol ?? ''
}

/** Presentational list: latest reading per horizon for each stock. Filters are applied here, on rows already read. */
export function IntelCollectionView({
  data,
  onlySymbols,
  filters = false,
}: {
  data: StockIntelligenceCollection
  onlySymbols?: string[]
  filters?: boolean
}) {
  const [horizon, setHorizon] = useState<IntelHorizon | 0>(0)
  const [state, setState] = useState<LifecycleState | ''>('')
  const only = onlySymbols ? new Set(onlySymbols.map((s) => s.toUpperCase())) : null
  const hs = INTEL_HORIZONS.filter((h) => data.audience === 'owner' || h === 5)
  const rows = data.stocks.filter((s) => {
    if (only && !only.has(rowSymbol(s.identity).toUpperCase()) && !only.has((s.identity.symbol ?? '').toUpperCase())) return false
    if (horizon && !s.horizons[String(horizon) as '5']?.latest) return false
    if (state && !hs.some((h) => s.horizons[String(h) as '5']?.latest?.lifecycle?.state === state)) return false
    return true
  })
  // D2: one sentence for the table, when a cell shown in it quotes measured evidence.
  const pastTest = rows
    .flatMap((s) => hs.filter((h) => !horizon || h === horizon).map((h) => s.horizons[String(h) as '5']?.latest?.research_note))
    .find(Boolean)
  return (
    <div data-testid="intel-collection">
      {filters && (
        <div className="tm-flex tm-wrap" style={{ gap: '0.6rem', marginBottom: '0.5rem' }}>
          <label className="tm-dim">
            Horizon{' '}
            <select value={horizon} onChange={(e) => setHorizon(Number(e.target.value) as IntelHorizon | 0)} aria-label="Horizon">
              <option value={0}>All horizons</option>
              {hs.map((h) => (
                <option key={h} value={h}>
                  {horizonTitle(h)}
                </option>
              ))}
            </select>
          </label>
          <label className="tm-dim">
            Progress{' '}
            <select value={state} onChange={(e) => setState(e.target.value as LifecycleState | '')} aria-label="Progress">
              {STATE_FILTERS.map((s) => (
                <option key={s} value={s}>
                  {s ? LIFECYCLE_TEXT[s] : 'Any progress'}
                </option>
              ))}
            </select>
          </label>
        </div>
      )}
      {rows.length === 0 ? (
        <p className="tm-dim" data-state="empty">
          No stocks have a saved reading for this view.
        </p>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Stock</th>
                {hs.filter((h) => !horizon || h === horizon).map((h) => (
                  <th key={h}>{horizonTitle(h)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((s) => (
                <tr key={s.identity.security_id ?? s.identity.symbol}>
                  <td>{rowSymbol(s.identity)}</td>
                  {hs.filter((h) => !horizon || h === horizon).map((h) => (
                    <td key={h} data-testid={`cell-${rowSymbol(s.identity)}-${h}`}>
                      {cell(s, h)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {pastTest && <p className="tm-dim">Measured evidence: {pastTest}</p>}
      {data.universe_capped && <p className="tm-dim">Only part of the stock list was checked.</p>}
      <details>
        <summary>About this data</summary>
        <ul>
          {data.limitations.map((l) => (
            <li key={l}>{l}</li>
          ))}
        </ul>
      </details>
    </div>
  )
}

/** Daily Scan / Discover section: ONE collection request for the page. Renders nothing when not available. */
export function StockIntelCollectionPanel({
  title,
  onlySymbols,
  filters,
}: {
  title: string
  onlySymbols?: string[]
  filters?: boolean
}) {
  const q = useQuery({
    queryKey: ['stockIntelCollection', (onlySymbols ?? []).join(',')],
    queryFn: () => fetchIntelCollection(100, onlySymbols),
    retry: false,
    staleTime: 60_000,
  })
  const res = q.data
  if (!res || res.state === 'unavailable') return null
  return (
    <div className="tm-card" style={{ marginTop: '0.9rem', padding: '0.9rem' }} data-testid="stock-intel-collection">
      <h3 style={{ marginTop: 0 }}>{title}</h3>
      <p className="tm-dim" style={{ marginTop: 0 }}>
        The latest saved reading for each model horizon. Horizons are never combined.
      </p>
      <IntelCollectionView data={res.data} onlySymbols={onlySymbols} filters={filters} />
    </div>
  )
}
