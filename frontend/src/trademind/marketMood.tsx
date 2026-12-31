// V3-D-03: the ONE wording of the market mood, for Today, Market, Portfolio, Reports and the stock page.
// The mood is what the last nightly Brain run decided, so it always carries that run's own date and time (`as_of`;
// `started_at` can be the later moment it was stored) and never reads as the live market. A newer daytime check that was
// stricter is shown beside it. Display only: the server chooses the run and the warning; nothing is worked out here.

import type { BrainDaytimeCheck, BrainRun } from '../api/types'
import { bannerReason, NO_BANNER_REASON } from './bannerReason'

export const NOT_LIVE = 'This is not the live market.'

const MODE_WORD: Record<string, string> = { NORMAL: 'normal', DEFENSIVE: 'careful', NO_NEW_TRADES: 'new buys are paused' }

/** "9 Dec 2026, 3:50 pm IST"; a plain day stays "9 Dec 2026". */
export function dateTimeIst(iso: string | null | undefined): string {
  const at = new Date(iso ?? NaN)
  if (!iso || Number.isNaN(at.getTime())) return 'time not available'
  const day = at.toLocaleDateString('en-IN', { timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', year: 'numeric' })
  if (/^\d{4}-\d{2}-\d{2}$/.test(iso)) return day
  const time = at.toLocaleTimeString('en-IN', { timeZone: 'Asia/Kolkata', hour: 'numeric', minute: '2-digit', hour12: true })
  return `${day}, ${time.toLowerCase()} IST`
}

/** The stored reason is quoted as it was written: it can say "today", which was the day of that run. */
export function saidThen(reason: string | null | undefined): string {
  const r = reason?.trim()
  return r ? `The Brain said then: “${/[.!?]$/.test(r) ? r : `${r}.`}”` : ''
}

/** "the last nightly Brain decision (9 Dec 2026, 3:50 pm IST)" */
export const lastDecision = (at: string | null | undefined) => `the last nightly Brain decision (${dateTimeIst(at)})`

type Mood = { mode: string | null; at: string | null | undefined; reason: string | null | undefined }

export function moodSentence({ mode, at, reason }: Mood): string {
  const label = `Market mood at ${lastDecision(at)}`
  if (!mode) return `${label}: not recorded.`
  return [`${label}: ${MODE_WORD[mode] ?? 'not available'}.`, saidThen(reason), NOT_LIVE].filter(Boolean).join(' ')
}

/** A newer daytime or "why" check that was stricter than the night. Null when there is none. */
export function daytimeWarning(check: BrainDaytimeCheck | null | undefined): string | null {
  if (!check) return null
  const said = saidThen(check.reason)
  return `A newer Brain check (${dateTimeIst(check.run_at)}) was stricter: ${MODE_WORD[check.mode] ?? 'not available'}.${said && ` ${said}`}`
}

export function DaytimeWarning({ check, testid = 'mood-daytime-warning' }: { check: BrainDaytimeCheck | null | undefined; testid?: string }) {
  const text = daytimeWarning(check)
  return text ? (
    <p style={{ margin: '0.2rem 0' }} data-testid={testid}>
      <b>{text}</b>
    </p>
  ) : null
}

/** The whole mood as one line (Portfolio, Reports). */
export function MarketMoodLine({ run, loaded }: { run: BrainRun | undefined; loaded: boolean }) {
  if (!run) {
    return (
      <p className="tm-dim tmn-small" data-testid="market-mood">
        Market mood: {loaded ? 'not available' : 'loading'}.
      </p>
    )
  }
  return (
    <>
      <p className="tmn-small" data-testid="market-mood">
        {moodSentence({ mode: run.banner.mode, at: run.as_of, reason: run.banner.headline })}
      </p>
      <DaytimeWarning check={run.stricter_daytime_check} />
    </>
  )
}

/** For a card that shows the mood as a big word: when it was decided. */
export function MoodWhen({ run }: { run: BrainRun }) {
  return (
    <span data-testid="mood-when">
      Decided at {lastDecision(run.as_of)}. {NOT_LIVE}
    </span>
  )
}

/** For the same card: the stored reason, quoted; the plain fallback when none was stored; null without a mood. */
export function moodReason(run: BrainRun): string | null {
  const reason = bannerReason(run.banner)
  return reason && reason !== NO_BANNER_REASON ? saidThen(reason) : reason
}
