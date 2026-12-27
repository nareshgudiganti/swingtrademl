// V2-M06-T02: the "Research history" tab on the stock's full-analysis page (owner only). The plain answer first
// (what is on record, from when to when, what is missing), then the dated timeline, the data checks and the limits,
// all from the server. Display only: nothing is counted, scored, re-ordered or filled in here. A read that failed is
// never shown as "nothing on record".

import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'

import { api } from '../api/client'
import type { StockIntelligenceDetail } from '../api/stockIntelligence'
import { EvidenceTimelineView } from './EvidenceTimelineCard'
import { dayText, type EvidenceTimelineData } from './evidenceTimeline'
import { INTEL_HORIZONS, isNotAvailable } from './intelLabels'
import { PageState, StaleNotice } from './PageState'
import { errorStatus, pickState, type QueryLike } from './stateRules'
import { ProfileStates, StockDataChecks } from './StockDataChecks'
import { fetchIntelDetail, type IntelResult } from './StockIntelPanel'

export type HistoryQuery<T> = QueryLike & { data?: T; refetch?: () => unknown }

type Detail = HistoryQuery<IntelResult<StockIntelligenceDetail> | null>

export function StockResearchHistory({ symbol, securityId }: { symbol: string; securityId?: number | null }) {
  // The stock's permanent number: from tonight's decision when the page has one, else looked up by symbol.
  const resolve = useQuery({
    queryKey: ['evt-resolve', symbol], queryFn: () => api.stockIntelligenceResolve(symbol), enabled: securityId == null, retry: false,
  })
  const id = securityId ?? resolve.data?.security_id
  const timeline = useQuery({
    queryKey: ['evt', id, null], queryFn: () => api.obsTimeline(id as number, null), enabled: id != null, retry: false,
  })
  // The same read as the stock page's "What each model horizon says" box (shared cache).
  const detail = useQuery({
    queryKey: ['stockIntelDetail', symbol], queryFn: () => fetchIntelDetail(symbol, id), enabled: id != null, retry: false, staleTime: 60_000,
  })
  return <ResearchHistoryView symbol={symbol} resolve={resolve} timeline={timeline} detail={detail} />
}

/** Pure display of the three reads. */
export function ResearchHistoryView({
  symbol,
  resolve,
  timeline,
  detail,
}: {
  symbol: string
  resolve: HistoryQuery<unknown>
  timeline: HistoryQuery<EvidenceTimelineData>
  detail: Detail
}) {
  // A refusal wins over anything already loaded: nothing of the history is drawn.
  const refused = [resolve, timeline, detail].find((q) => isNotAvailable(q.error))
  if (refused || detail.data?.state === 'unavailable') {
    return (
      <div data-testid="research-history">
        <PageState kind={errorStatus(refused?.error) === 401 ? 'signed-out' : 'forbidden'} what="the research history" />
      </div>
    )
  }
  const unknownStock = resolve.isError && errorStatus(resolve.error) === 404
  const stock = detail.data?.state === 'ok' ? detail.data.data : undefined
  // A lookup that failed blocks both reads, so it is what each of them reports.
  const first = resolve.isError ? resolve : timeline
  const data = timeline.data

  return (
    <div className="sp-stack" data-testid="research-history" style={{ overflowWrap: 'anywhere' }}>
      {unknownStock ? (
        <section className="sp-card">
          <p data-testid="history-unknown">
            The app could not find a stock under {symbol}. Check the spelling, or try the stock’s current symbol.
          </p>
        </section>
      ) : !data ? (
        <section className="sp-card">
          <PageState
            kind={notReady(first)}
            what={`the history of ${symbol}`}
            error={first.error}
            onRetry={first.refetch}
            title="This does not mean nothing was saved."
            reason="The app could not find this stock’s history. This does not mean nothing was saved."
          />
        </section>
      ) : (
        <>
          <Answer symbol={symbol} data={data} stock={stock} detail={detail} />
          <section className="sp-card sp-stack" aria-label="Dated records">
            <div>
              <h2 className="sp-h2">Dated records</h2>
              <div className="sp-sub">What the app saved about this stock, day by day, and where each line comes from.</div>
            </div>
            <StaleNotice q={timeline} />
            <EvidenceTimelineView q={{ data }} canPickTime={false} />
          </section>
        </>
      )}

      {!unknownStock && data && (
        <section className="sp-card sp-stack" aria-label="Data checks and limits">
          <h2 className="sp-h2">Data checks and limits</h2>
          {stock ? <Checks stock={stock} detail={detail} /> : <DetailState symbol={symbol} detail={detail} />}
          <p className="sp-small">
            Limits that apply to all stocks are written in the <Link to="/trademind/research-journal">research journal</Link>.
          </p>
        </section>
      )}
    </div>
  )
}

/** The state of a read that has no data yet. An answer without data (a stock the server does not have) is "not found". */
function notReady(q: HistoryQuery<unknown>) {
  const kind = pickState(q)
  return kind === 'ready' || kind === 'empty' ? 'not-found' : kind
}

function DetailState({ symbol, detail }: { symbol: string; detail: Detail }) {
  return (
    <PageState
      kind={notReady(detail)}
      what={`the data checks for ${symbol}`}
      error={detail.error}
      onRetry={detail.refetch}
      reason="The app could not find this stock’s data checks. This does not mean there are no problems."
    />
  )
}

/** The plain answer: the period looked at, the first and last record in the server's order, and what is missing. */
function Answer({
  symbol,
  data,
  stock,
  detail,
}: {
  symbol: string
  data: EvidenceTimelineData
  stock: StockIntelligenceDetail | undefined
  detail: Detail
}) {
  const records = data.events.filter((e) => e.kind !== 'renamed')
  const from = records[0]?.session_date
  const to = records.at(-1)?.session_date
  const since = dayText(data.window.since)
  const until = dayText(data.window.until)
  const headline = !from
    ? `No saved research was found for ${symbol} between ${since} and ${until}.`
    : from === to
      ? `Saved research for ${symbol} in this period is all from ${dayText(from)}.`
      : `Saved research for ${symbol} in this period runs from ${dayText(from)} to ${dayText(to!)}.`
  const missing = stock ? missingLines(stock) : []
  const research = stock ? Object.values(stock.horizons).filter((h) => h.research_only).map((h) => `${h.horizon_days}-day`) : []

  return (
    <section className="sp-card sp-stack" aria-label="What is on record" data-testid="history-answer">
      <p className="sp-bigtext" style={{ margin: 0 }}>{headline}</p>
      <p style={{ margin: 0 }}>
        This screen looks only at {since} to {until}. Older records are not shown here.
        {data.truncated ? ' The list is cut short: some older entries in this period are not shown.' : ''}
      </p>
      {missing.length > 0 && (
        <div>
          <h3 className="sp-h3">What is missing or out of date</h3>
          <ul style={{ margin: '0.3rem 0', paddingLeft: '1.1rem' }} data-testid="history-missing">
            {missing.map((m) => <li key={m}>{m}</li>)}
          </ul>
        </div>
      )}
      {!stock && (
        <p className="sp-small" style={{ margin: 0 }}>
          {detail.isError || detail.data === null
            ? 'What is missing could not be checked just now.'
            : 'Still checking what is missing…'}
        </p>
      )}
      <p className="sp-small" style={{ margin: 0 }}>
        This is history: not proof that a model works, and not advice to buy or sell.
        {research.length > 0 ? ` ${research.join(' and ')} lines are research only.` : ''}
      </p>
    </section>
  )
}

/** Only what the server itself says is absent or old. */
function missingLines(stock: StockIntelligenceDetail): string[] {
  const out: string[] = []
  for (const h of INTEL_HORIZONS) {
    const d = stock.horizons[String(h) as '5']
    if (!d) continue
    // Not the server's note: its "no record" reads as "no score", and a saved score can exist without a research record.
    if (d.status === 'no_record') out.push(`No ${h}-day research record is on file.`)
    else if (d.latest && !d.latest_is_latest_session)
      out.push(`The latest ${h}-day research record is from ${dayText(d.latest.session_date)}, older than the latest trading day.`)
  }
  const bar = stock.context.latest_bar_date
  if (stock.context.state === 'stale' && bar) out.push(`Prices are out of date: the latest on file is ${dayText(bar)}.`)
  else if (stock.states?.freshness === 'no_prices') out.push('There are no prices on file for this stock.')
  return out
}

/** The newest saved 5-day score (the server lists them newest first); an entry without a number is not a score. */
function newestSavedScore(stock: StockIntelligenceDetail) {
  const s = stock.horizons['5']?.score_history?.find((x) => x.score != null)
  return s?.score != null ? { score: s.score, day: dayText(s.session_date) } : null
}

function Checks({ stock, detail }: { stock: StockIntelligenceDetail; detail: Detail }) {
  const bar = stock.context.latest_bar_date
  return (
    <>
      <StaleNotice q={detail} />
      <ProfileStates
        states={stock.states}
        latestBar={bar}
        score={stock.horizons['5']?.latest?.score}
        scoreGap={stock.data_checks?.score_gap}
        savedScore={newestSavedScore(stock)}
        showCoverage={!stock.data_checks?.eligibility}
      />
      <StockDataChecks checks={stock.data_checks} />
      <p className="sp-small">
        Source: the app’s stored prices and records{bar ? `, latest price ${dayText(bar)}` : ''}.
      </p>
      {stock.limitations.length > 0 && (
        <div>
          <h3 className="sp-h3">Limits of these records</h3>
          <ul style={{ margin: '0.3rem 0', paddingLeft: '1.1rem' }} data-testid="history-limits">
            {stock.limitations.map((l) => <li key={l}>{l}</li>)}
          </ul>
          <p className="sp-small">
            From the app’s stock record for {dayText(stock.window.since)} to {dayText(stock.window.until)}.
          </p>
        </div>
      )}
    </>
  )
}
