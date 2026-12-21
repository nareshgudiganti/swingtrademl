// #516: the owner's banner for urgent Telegram alerts that did not get through. Pure rules; the banner component
// (AlertHealthBanner.tsx) renders them. The server list (GET /admin/alert-health) holds only alerts that gave up or
// were refused, from the last day. "Got it" is remembered in this browser only (localStorage): the server record
// is never changed from here. An alert leaves the server list on its own when a retry gets through or it ages out.

import type { AlertHealthRow } from '../api/types'

export const ACK_KEY = 'tm.alertHealth.acked'
/** The stored list keeps only the newest acknowledgements. Ids are random and never reused, so old ones are harmless. */
export const MAX_ACKS = 50

/** The part of localStorage the rules use, so tests can pass a stand-in. */
export type AckStore = Pick<Storage, 'getItem' | 'setItem'>

export type Banner = { headline: string; lines: string[]; ids: string[] }

const EVENT_WORDS: Record<string, string> = {
  signal: 'a new trade idea',
  order: 'an order',
  fill: 'a filled order',
  error: 'a system error',
  daily_summary: 'the daily summary',
  system: 'a system notice',
  // Routine (informational) messages are recorded under their alert type (V2-M06-T05 N4).
  trade_ideas: 'a trade idea message',
  paper_buys: 'a practice buy message',
  holding_warnings: 'a holding warning',
  weekly_report: 'the weekly report',
  app_status: 'an app status message',
}

const LOST = 'not delivered (the retry was interrupted by a restart)'

function line(r: AlertHealthRow): string {
  const about = `About ${EVENT_WORDS[r.event ?? ''] ?? 'an alert'}`
  if (r.retry_lost) return `${about}: ${LOST}.`
  if (r.state === 'permanent') {
    return `${about}: Telegram refused it, so it will keep failing until the bot settings are fixed.`
  }
  const tries = r.attempts && r.attempts > 1 ? `We tried ${r.attempts} times, then stopped.` : 'We stopped trying.'
  return `${about}: Telegram was busy or down. ${tries}`
}

/** The banner to show, or null when every listed alert is acknowledged (or none failed). */
export function bannerFor(rows: AlertHealthRow[], acked: Set<string>): Banner | null {
  const open = rows.filter((r) => !acked.has(r.id))
  if (open.length === 0) return null
  const n = open.length
  return {
    headline: `${n} urgent Telegram ${n === 1 ? 'alert' : 'alerts'} didn't reach your phone`,
    lines: open.map(line),
    ids: open.map((r) => r.id),
  }
}

export function loadAcks(store: AckStore): Set<string> {
  try {
    const v = JSON.parse(store.getItem(ACK_KEY) ?? '[]')
    return new Set(Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [])
  } catch {
    return new Set()
  }
}

export function saveAcks(store: AckStore, acked: Set<string>): void {
  try {
    store.setItem(ACK_KEY, JSON.stringify([...acked].slice(-MAX_ACKS)))
  } catch {
    // storage blocked (private mode): the banner simply shows again on the next visit
  }
}

/** Keep only acknowledgements for alerts still listed. An empty list is never trusted for this: the server reads a
 *  half-written failure record as empty, and pruning then would bring back alerts the owner already acknowledged
 *  (review #757 L1). Stale ids are harmless; MAX_ACKS bounds the stored list. */
export function pruneAcks(acked: Set<string>, rows: AlertHealthRow[]): Set<string> {
  if (rows.length === 0) return acked
  const live = new Set(rows.map((r) => r.id))
  return new Set([...acked].filter((id) => live.has(id)))
}

// ------------------------------------------------------------------ #517: Admin view --

export type Tone = 'green' | 'amber' | 'red' | 'grey'

/** A UTC time written in IST, e.g. "8 Dec, 4:00 pm IST". */
export function istTime(iso: string): string {
  const s = new Date(iso).toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: 'numeric',
    month: 'short',
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  })
  return `${s.replace(/\s?(am|pm)$/i, (m) => ` ${m.trim().toLowerCase()}`)} IST`
}

function ago(iso: string, now: Date): string {
  const min = Math.max(0, Math.round((now.getTime() - new Date(iso).getTime()) / 60_000))
  if (min < 1) return 'just now'
  if (min < 60) return `${min} ${min === 1 ? 'minute' : 'minutes'} ago`
  const h = Math.round(min / 60)
  if (h < 48) return `${h} ${h === 1 ? 'hour' : 'hours'} ago`
  const d = Math.round(h / 24)
  return `${d} days ago`
}

/**
 * Silence longer than this turns the last-send badge amber. Almost every job that messages Telegram runs Monday to
 * Friday (workers/scheduler.py); the Saturday and Sunday jobs do not send on their own. So a normal quiet stretch is
 * Friday's last send (about 10 pm IST) to Monday's first (about 6 am IST), roughly 56 hours, or about 80 hours when
 * the Monday or Friday is a market holiday. 96 hours covers that with room to spare, so a weekend never false-alarms;
 * longer silence means alerts may have stopped working quietly.
 */
export const QUIET_HOURS = 96

/** The last message that got through, and whether the silence since then is longer than a weekend plus a holiday. */
export function lastSuccessText(iso: string | null, now: Date): { text: string; tone: Tone } {
  if (!iso) return { text: 'Not recorded yet', tone: 'grey' }
  const hours = (now.getTime() - new Date(iso).getTime()) / 3_600_000
  return { text: `${istTime(iso)} (${ago(iso, now)})`, tone: hours > QUIET_HOURS ? 'amber' : 'green' }
}

const ANSWER: Record<number, string> = {
  400: 'Bad request',
  401: 'Not authorised',
  403: 'Blocked by the chat',
  404: 'Bot not found',
  429: 'Too many messages',
}

export type HistoryRow = { id: string; when: string; what: string; outcome: string; answer: string; tone: Tone }

/** Each failure in plain words for Admin: when (IST), what kind of alert, what happened, what Telegram answered. */
export function historyRows(rows: AlertHealthRow[]): HistoryRow[] {
  return rows.map((r) => {
    const what = EVENT_WORDS[r.event ?? ''] ?? 'an alert'
    const tries = r.attempts ?? 0
    let outcome: string
    let tone: Tone = 'red'
    if (r.retry_lost) outcome = LOST[0]!.toUpperCase() + LOST.slice(1)
    else if (r.state === 'info_failed') {
      // A routine message: one try, no automatic resend (#358). Never on the urgent banner.
      const n = r.attempts ?? 1
      outcome = n > 1 ? `Not delivered (routine message, failed ${n} times)` : 'Not delivered (routine message)'
      tone = 'amber'
    }
    else if (r.state === 'permanent') outcome = 'Refused by Telegram (will keep failing until the bot settings are fixed)'
    else if (r.state === 'retrying') {
      outcome = `Still retrying (${tries} ${tries === 1 ? 'try' : 'tries'} so far)`
      tone = 'amber'
    } else outcome = `Gave up after ${tries} ${tries === 1 ? 'try' : 'tries'}`
    const s = r.status
    const answer = s == null ? 'No answer (network)' : s >= 500 ? `Telegram busy or down (${s})` : `${ANSWER[s] ?? 'Refused'} (${s})`
    return {
      id: r.id,
      when: r.last_attempt_at ? istTime(r.last_attempt_at) : '—',
      what: what[0]!.toUpperCase() + what.slice(1),
      outcome,
      answer,
      tone,
    }
  })
}
