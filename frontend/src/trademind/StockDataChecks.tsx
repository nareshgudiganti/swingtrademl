// Owner stock profile, item 7: two read-only checks beside the model readings, both as of the same trading day as
// the profile. Display only: nothing here changes a decision (the brain makes its own). A part the server could not
// read says "not available"; it is never shown as fine.

import { dayText } from './evidenceTimeline'
import { scorePoints } from './scoreText'
import { kindFromRatio, unadjustedSentence } from './splitText'
import type { IntelCorrectionItem, IntelCorrections, IntelDataChecks, IntelDataQuality, IntelEligibility, IntelProfileStates, IntelScoreGap, IntelSplitNote, StockIntelligenceDetail } from '../api/stockIntelligence'

const PART_LABEL: Record<string, string> = {
  freshness: 'Prices are up to date',
  completeness: 'Enough price history',
  plausibility: 'Prices look real',
  consistency: "Each day's prices fit together",
  corporate_action_integrity: 'Big price jumps are explained',
}

const NOT_AVAILABLE = 'Not available.'

const shortDate = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })

function QualityLines({ q, member }: { q: IntelDataQuality | null | undefined; member?: boolean }) {
  if (!q || !Number.isFinite(q.score)) return <p className="tm-dim" data-testid="dq-na">Price data quality: {NOT_AVAILABLE}</p>
  return (
    <div data-testid="dq">
      <p style={{ margin: '0.2rem 0' }}>
        Price data quality: {Math.round(q.score * 100)} out of 100
        {q.fresh
          ? ''
          : member
            ? ` (out of date${q.last_bar_date ? `: the latest price is from ${shortDate(q.last_bar_date)}` : ''})`
            : ' (the prices are not trusted today)'}
      </p>
      <ul style={{ margin: '0.2rem 0', paddingLeft: '1.1rem' }}>
        {q.components.map((c) => (
          <li key={c.name} data-testid={`dq-${c.name}`}>
            <strong>{c.ok ? 'OK' : 'Problem'}</strong> · {PART_LABEL[c.name] ?? c.name}
            {c.reason && <span className="tm-dim"> — {c.reason}</span>}
          </li>
        ))}
      </ul>
    </div>
  )
}

function EligibilityLines({ e }: { e: IntelEligibility | null | undefined }) {
  if (!e) return <p className="tm-dim" data-testid="elig-na">Would the brain consider it: {NOT_AVAILABLE}</p>
  if (e.status === 'eligible')
    return (
      <p style={{ margin: '0.2rem 0' }} data-testid="elig">
        The brain would consider this stock for a new idea.
      </p>
    )
  if (e.status === 'not_followed')
    return (
      <p style={{ margin: '0.2rem 0' }} data-testid="elig">
        The brain does not look at this stock. <span className="tm-dim">{e.details.join(' ')}</span>
      </p>
    )
  return (
    <div data-testid="elig">
      <p style={{ margin: '0.2rem 0' }}>The brain would not consider this stock for a new idea:</p>
      <ul style={{ margin: '0.2rem 0', paddingLeft: '1.1rem' }}>
        {e.reasons.map((r) => (
          <li key={r.code}>{r.text}</li>
        ))}
      </ul>
      {e.details.length > 0 && <p className="tm-dim" style={{ margin: '0.2rem 0' }}>{e.details.join(' ')}</p>}
    </div>
  )
}

/** The split note: a recorded split whose step is still in the stored prices is named in the corporate-actions block's own
 *  words; a split that could not be checked says "can't tell", never fine; "ok" and an older server say nothing. */
export function SplitNoteLine({ note }: { note: IntelSplitNote | null | undefined }) {
  if (!note || note.state === 'ok') return null
  if (note.state === 'unknown') {
    return (
      <p className="tm-dim" style={{ margin: '0.2rem 0' }} data-testid="split-note-unknown">
        Splits: can&apos;t tell whether the price history needs an adjustment.
      </p>
    )
  }
  if (!note.ex_date) return null
  return (
    <p style={{ margin: '0.2rem 0' }} data-testid="split-note">
      <b>{unadjustedSentence(kindFromRatio(note.ratio), note.ex_date)}</b>{' '}
      <span className="tm-dim">Recent score changes may not be real.</span>
    </p>
  )
}

const WINDOW_SESSIONS = 20

const dayWord = (iso: string) => shortDate(iso.slice(0, 10))
const money = (v: number) => v.toFixed(2)

/** What changed in one stored bar, from the stored numbers only: the close when it moved, else the volume, else "other prices". */
function changeText(i: IntelCorrectionItem): string {
  if (i.old_close !== i.new_close) {
    const pct = i.close_change_pct == null ? '' : ` (${i.close_change_pct >= 0 ? '+' : ''}${(i.close_change_pct * 100).toFixed(1)}%)`
    return `close ${money(i.old_close)} to ${money(i.new_close)}${pct}`
  }
  if (i.old_volume !== i.new_volume) return `volume ${i.old_volume.toLocaleString('en-IN')} to ${i.new_volume.toLocaleString('en-IN')}`
  return 'other prices of the day'
}

/** Owner only: was a stored price of this stock changed after we stored it (V2-M01-T05 slice 2). "On record" wording:
 *  rows exist only since the table was added, so zero is "none on record", never "none". `undefined` = an older server: say nothing. */
export function CorrectionsLine({ corrections }: { corrections: IntelCorrections | null | undefined }) {
  if (corrections === undefined) return null
  if (corrections === null)
    return <p className="tm-dim" style={{ margin: '0.2rem 0' }} data-testid="corrections-na">Changed prices: {NOT_AVAILABLE}</p>
  if (corrections.state === 'none_on_record')
    return (
      <p className="tm-dim" style={{ margin: '0.2rem 0' }} data-testid="corrections-none">
        {`No changed prices on record for the last ${WINDOW_SESSIONS} sessions.`}
      </p>
    )
  const n = corrections.count
  return (
    <div data-testid="corrections">
      <ul style={{ margin: '0.2rem 0', paddingLeft: '1.1rem' }}>
        {corrections.items.map((i) => (
          <li key={`${i.day}-${i.corrected_at}`} data-testid="corrections-item">
            {`Price for ${dayWord(i.day)} was changed after we stored it: ${changeText(i)}, recorded ${dayWord(i.corrected_at)}.`}
          </li>
        ))}
      </ul>
      <p className="tm-dim" style={{ margin: '0.2rem 0' }}>
        {`${n} changed ${n === 1 ? 'bar' : 'bars'} on record in the last ${WINDOW_SESSIONS} sessions.`}
      </p>
    </div>
  )
}

const MEMBER_NOTE = 'For information only. It describes the price data, not a reason to buy or sell.'

export const NOT_COVERED_TEXT = 'This stock is not covered.'

const longDate = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })

function freshnessText(f: IntelProfileStates['freshness'], latestBar: string | null | undefined): string {
  if (f === 'fresh') return latestBar ? `Prices are up to date (latest: ${longDate(latestBar)}).` : 'Prices are up to date.'
  if (f === 'stale')
    return latestBar ? `Prices are out of date: the latest on file is ${longDate(latestBar)}.` : 'Prices are out of date.'
  return 'There are no prices on file for this stock.'
}

/** How many trading days the stock's record is read for (the server's own default). The no-score line names it. */
export const RECORD_SESSIONS = 30

/** The newest saved 5-day score (the server lists them newest first); an entry without a number is not a score. */
export function newestSavedScore(stock: StockIntelligenceDetail) {
  const s = stock.horizons['5']?.score_history?.find((x) => x.score != null)
  return s?.score != null ? { score: s.score, day: dayText(s.session_date) } : null
}

/** What is on file for this stock, in plain words, for the owner and for members. Stored facts only; a missing one says
 *  so and is never filled in. `showCoverage` is false when the data checks already say whether the stock is covered. */
export function ProfileStates({
  states,
  latestBar,
  showCoverage = true,
  score,
  scoreGap,
  savedScore,
  member = false,
}: {
  states: IntelProfileStates | undefined
  latestBar?: string | null
  showCoverage?: boolean
  /** The stored 5-day score (0-1), when one is on file. */
  score?: number | null
  /** Owner only: why no score is on file (from the data checks). Shown under the no-score line, never as a cause it cannot prove. */
  scoreGap?: IntelScoreGap | null
  /** The newest saved 5-day score, for a stock whose research record has none: said instead of "no score". */
  savedScore?: { score: number; day: string } | null
  /** A member is not shown the saved score or its day, only that the research record has no score. */
  member?: boolean
}) {
  if (!states) return null
  const noScore = states.score !== 'available' && !savedScore
  return (
    <ul style={{ margin: '0.2rem 0', paddingLeft: '1.1rem' }} data-testid="profile-states">
      <li data-testid="state-resolved">This stock is on the supported list.</li>
      {showCoverage && states.coverage !== 'unknown' && (
        <li data-testid="state-coverage">{states.coverage === 'covered' ? 'This stock is covered.' : NOT_COVERED_TEXT}</li>
      )}
      <li data-testid="state-score">
        {states.score === 'available'
          ? `A 5-day score is on file${scorePoints(score) != null ? `: ${scorePoints(score)} out of 100 (a ranking number, not a chance of profit)` : ''}.`
          : savedScore && member
            ? 'This stock’s research record has no 5-day score.'
              : savedScore
                ? `A saved 5-day score is on file from ${savedScore.day}: ${scorePoints(savedScore.score)} out of 100 (a ranking number, not a chance of profit).`
                : `No 5-day score is on file for this stock in the last ${RECORD_SESSIONS} trading days.`}
        {noScore && scoreGap?.text && (
          <span className="tm-dim" data-testid="state-score-gap"> {scoreGap.text}</span>
        )}
      </li>
      <li data-testid="state-freshness">{freshnessText(states.freshness, latestBar)}</li>
    </ul>
  )
}

/** The member version: parts and a plain result only. No reasons, no details, nothing about how stocks are chosen. */
function MemberChecks({ checks }: { checks: IntelDataChecks }) {
  const e = checks.eligibility
  return (
    <section data-testid="intel-data-checks-member" style={{ margin: '0.7rem 0' }}>
      <h4 style={{ margin: 0 }}>
        Data checks{checks.session ? ` (trading day ${shortDate(checks.session)})` : ''}
      </h4>
      <QualityLines q={checks.data_quality} member />
      <SplitNoteLine note={checks.split_note} />
      {!e ? (
        <p className="tm-dim" data-testid="elig-na">Idea check: {NOT_AVAILABLE}</p>
      ) : (
        <p style={{ margin: '0.2rem 0' }} data-testid="elig">
          {e.status === 'eligible' && 'This stock is open to new ideas.'}
          {e.status === 'not_eligible' && 'This stock is not open to new ideas right now.'}
          {e.status === 'not_eligible' && (e.reasons ?? []).map((r) => (
            <span key={r.code} className="tm-dim" style={{ display: 'block' }} data-testid="elig-reason">{r.text}</span>
          ))}
          {(e.status === 'not_covered' || e.status === 'not_followed') && NOT_COVERED_TEXT}
        </p>
      )}
      <p className="tm-dim" style={{ margin: '0.2rem 0' }}>{MEMBER_NOTE}</p>
    </section>
  )
}

/** The owner's data checks. `checks` undefined/null = an older server that does not send them: both say "not available". */
export function StockDataChecks({ checks }: { checks: IntelDataChecks | null | undefined }) {
  if (checks?.audience === 'member') return <MemberChecks checks={checks} />
  return (
    <section data-testid="intel-data-checks" style={{ margin: '0.7rem 0' }}>
      <h4 style={{ margin: 0 }}>
        Data checks{checks?.session ? ` (trading day ${shortDate(checks.session)})` : ''}
      </h4>
      <QualityLines q={checks?.data_quality} />
      <SplitNoteLine note={checks?.split_note} />
      <CorrectionsLine corrections={checks?.corrections} />
      <EligibilityLines e={checks?.eligibility} />
      <p className="tm-dim" style={{ margin: '0.2rem 0' }}>
        For information only. The brain makes its own decisions from its own checks.
      </p>
    </section>
  )
}
