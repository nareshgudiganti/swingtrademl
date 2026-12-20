import { describe, expect, it } from 'vitest'

import type { AlertHealthRow } from '../api/types'
import { ACK_KEY, bannerFor, historyRows, istTime, lastSuccessText, loadAcks, pruneAcks, saveAcks, type AckStore } from './alertHealthRules'

const row = (id: string, over: Partial<AlertHealthRow> = {}): AlertHealthRow => ({
  id,
  state: 'gave_up',
  event: 'order',
  status: 503,
  attempts: 3,
  first_failed_at: '2026-12-08T10:00:00+00:00',
  last_attempt_at: '2026-12-08T10:06:00+00:00',
  retry_lost: false,
  ...over,
})

function memoryStore(seed: Record<string, string> = {}): AckStore & { data: Record<string, string> } {
  const data = { ...seed }
  return {
    data,
    getItem: (k) => data[k] ?? null,
    setItem: (k, v) => {
      data[k] = v
    },
  }
}

describe('bannerFor', () => {
  it('shows nothing when no urgent alert failed', () => {
    expect(bannerFor([], new Set())).toBeNull()
  })

  it('shows one failed alert in plain words', () => {
    const b = bannerFor([row('a1')], new Set())!
    expect(b.headline).toBe("1 urgent Telegram alert didn't reach your phone")
    expect(b.lines).toEqual(['About an order: Telegram was busy or down. We tried 3 times, then stopped.'])
    expect(b.ids).toEqual(['a1'])
  })

  it('explains a refused alert as one that needs fixing, not waiting', () => {
    const b = bannerFor([row('b2', { state: 'permanent', event: 'error', status: 401, attempts: 1 })], new Set())!
    expect(b.lines[0]).toBe(
      'About a system error: Telegram refused it, so it will keep failing until the bot settings are fixed.',
    )
  })

  it('counts several and names an unknown kind of alert generically', () => {
    const b = bannerFor([row('a1'), row('c3', { event: 'something_new' })], new Set())!
    expect(b.headline).toBe("2 urgent Telegram alerts didn't reach your phone")
    expect(b.lines[1]).toMatch(/^About an alert:/)
  })

  it('clears once the owner acknowledged every alert shown', () => {
    expect(bannerFor([row('a1')], new Set(['a1']))).toBeNull()
  })

  it('comes back for a new failure after an acknowledgement', () => {
    const b = bannerFor([row('a1'), row('d4')], new Set(['a1']))!
    expect(b.ids).toEqual(['d4'])
  })

  it('never shows the HTTP status code or attempt times as raw numbers in the headline', () => {
    const b = bannerFor([row('a1', { status: 429 })], new Set())!
    expect(b.headline).not.toMatch(/429|HTTP/)
    expect(b.lines.join(' ')).not.toMatch(/429|HTTP/)
  })
})

describe('acknowledgements in this browser', () => {
  it('starts empty when nothing is stored or storage is broken', () => {
    expect(loadAcks(memoryStore())).toEqual(new Set())
    expect(loadAcks(memoryStore({ [ACK_KEY]: 'not json' }))).toEqual(new Set())
    const broken: AckStore = {
      getItem: () => {
        throw new Error('blocked')
      },
      setItem: () => {
        throw new Error('blocked')
      },
    }
    expect(loadAcks(broken)).toEqual(new Set())
    expect(() => saveAcks(broken, new Set(['a1']))).not.toThrow()
  })

  it('round-trips the acknowledged ids', () => {
    const store = memoryStore()
    saveAcks(store, new Set(['a1', 'b2']))
    expect(loadAcks(store)).toEqual(new Set(['a1', 'b2']))
  })

  it('forgets ids that are no longer in the list (recovered or aged out)', () => {
    expect(pruneAcks(new Set(['a1', 'gone']), [row('a1')])).toEqual(new Set(['a1']))
  })

  it('keeps every acknowledgement when a read comes back empty (a half-written record reads as empty)', () => {
    const acked = new Set(['a1', 'b2'])
    expect(pruneAcks(acked, [])).toEqual(acked)
    // ...so the alerts the owner already acknowledged do not come back on the next read.
    expect(bannerFor([row('a1'), row('b2')], pruneAcks(acked, []))).toBeNull()
  })

  it('stores at most the newest 50 acknowledgements', () => {
    const store = memoryStore()
    saveAcks(store, new Set(Array.from({ length: 60 }, (_, i) => `id${i}`)))
    const kept = loadAcks(store)
    expect(kept.size).toBe(50)
    expect(kept.has('id59')).toBe(true)
    expect(kept.has('id0')).toBe(false)
  })
})

describe('#517: a retry lost to a restart', () => {
  it('says so in plain words in the banner', () => {
    const b = bannerFor([row('r1', { retry_lost: true, attempts: 1 })], new Set())!
    expect(b.lines[0]).toBe('About an order: not delivered (the retry was interrupted by a restart).')
  })
})

describe('#517: admin view', () => {
  const NOW = new Date('2026-12-08T11:00:00+00:00')

  it('writes times in IST', () => {
    expect(istTime('2026-12-08T10:30:00+00:00')).toBe('8 Dec, 4:00 pm IST')
  })

  it('says when a message last got through, and how long ago', () => {
    expect(lastSuccessText('2026-12-08T10:30:00+00:00', NOW)).toEqual({
      text: '8 Dec, 4:00 pm IST (30 minutes ago)',
      tone: 'green',
    })
    expect(lastSuccessText('2026-12-07T09:00:00+00:00', NOW).text).toBe('7 Dec, 2:30 pm IST (26 hours ago)')
  })

  it('does not false-alarm over a weekend plus a holiday, only after 96 hours of silence (d9 L1)', () => {
    // Friday 10:05 pm IST to Tuesday 6:10 am IST (Monday a market holiday) is about 80 hours: still fine.
    expect(lastSuccessText('2026-12-04T16:35:00+00:00', new Date('2026-12-08T00:40:00+00:00')).tone).toBe('green')
    expect(lastSuccessText('2026-12-04T10:00:00+00:00', new Date('2026-12-08T09:59:00+00:00')).tone).toBe('green')
    expect(lastSuccessText('2026-12-04T10:00:00+00:00', new Date('2026-12-08T10:01:00+00:00')).tone).toBe('amber')
  })

  it('says "just now" instead of "0 minutes ago" (d9 L2)', () => {
    expect(lastSuccessText('2026-12-08T10:59:50+00:00', NOW).text).toBe('8 Dec, 4:29 pm IST (just now)')
  })

  it('says "not recorded yet" instead of inventing a time', () => {
    expect(lastSuccessText(null, NOW)).toEqual({ text: 'Not recorded yet', tone: 'grey' })
  })

  it('turns each failure into plain words: when, what, what happened, what Telegram answered', () => {
    const rows = historyRows([
      row('a', { state: 'retrying', attempts: 2, status: 429 }),
      row('b', { state: 'gave_up', attempts: 3, status: null }),
      row('c', { state: 'permanent', attempts: 1, status: 401, event: 'error' }),
      row('d', { state: 'gave_up', attempts: 1, retry_lost: true, event: 'signal', status: null }),
    ])
    expect(rows.map((r) => r.outcome)).toEqual([
      'Still retrying (2 tries so far)',
      'Gave up after 3 tries',
      'Refused by Telegram (will keep failing until the bot settings are fixed)',
      'Not delivered (the retry was interrupted by a restart)',
    ])
    expect(rows.map((r) => r.answer)).toEqual(['Too many messages (429)', 'No answer (network)', 'Not authorised (401)', 'No answer (network)'])
    expect(rows[2]!.what).toBe('A system error')
    expect(rows[3]!.what).toBe('A new trade idea')
    expect(rows[0]!.when).toBe('8 Dec, 3:36 pm IST')
    expect(rows.map((r) => r.tone)).toEqual(['amber', 'red', 'red', 'red'])
  })

  it('names a failed routine message by its kind and calls it not delivered, in amber (V2-M06-T05 N4)', () => {
    const kinds = ['trade_ideas', 'paper_buys', 'holding_warnings', 'daily_summary', 'weekly_report', 'app_status']
    const rows = historyRows(kinds.map((event, i) => row(`i${i}`, { state: 'info_failed', attempts: 1, status: 500, event })))
    expect(rows.map((r) => r.what)).toEqual([
      'A trade idea message',
      'A practice buy message',
      'A holding warning',
      'The daily summary',
      'The weekly report',
      'An app status message',
    ])
    expect(new Set(rows.map((r) => r.outcome))).toEqual(new Set(['Not delivered (routine message)']))
    expect(new Set(rows.map((r) => r.tone))).toEqual(new Set(['amber']))
  })

  it('counts repeated failures of one routine kind on its single row', () => {
    const [r] = historyRows([row('h', { state: 'info_failed', attempts: 4, status: 500, event: 'holding_warnings' })])
    expect(r!.outcome).toBe('Not delivered (routine message, failed 4 times)')
  })
})
