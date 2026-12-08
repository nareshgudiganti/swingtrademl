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
}

function line(r: AlertHealthRow): string {
  const about = `About ${EVENT_WORDS[r.event ?? ''] ?? 'an alert'}`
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
