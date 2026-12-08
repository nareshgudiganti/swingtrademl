import { describe, expect, it } from 'vitest'

import type { AlertHealthRow } from '../api/types'
import { ACK_KEY, bannerFor, loadAcks, pruneAcks, saveAcks, type AckStore } from './alertHealthRules'

const row = (id: string, over: Partial<AlertHealthRow> = {}): AlertHealthRow => ({
  id,
  state: 'gave_up',
  event: 'order',
  status: 503,
  attempts: 3,
  first_failed_at: '2026-12-08T10:00:00+00:00',
  last_attempt_at: '2026-12-08T10:06:00+00:00',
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
