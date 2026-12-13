import { describe, expect, it } from 'vitest'

import { missedSessions } from './runAge'
import { statusChip } from './statusChip'

// 2026-12-04 is a Friday; 7 Dec is the next Monday.
describe('how many trading days a run has missed', () => {
  it('last night\'s run is current, however the weekend falls', () => {
    expect(missedSessions('2026-12-03', '2026-12-04', [])).toBe(0) // Thu night, viewed Fri
    expect(missedSessions('2026-12-04', '2026-12-05', [])).toBe(0) // Fri night, viewed Sat
    expect(missedSessions('2026-12-04', '2026-12-07', [])).toBe(0) // Fri night, viewed Mon
    expect(missedSessions('2026-12-04', '2026-12-04', [])).toBe(0) // same day
  })
  it('a run whose next evening was skipped is old', () => {
    expect(missedSessions('2026-12-03', '2026-12-07', [])).toBe(1) // Thu run, Fri run missing, viewed Mon
    expect(missedSessions('2026-11-20', '2026-12-04', [])).toBe(9)
  })
  it('a listed holiday is not a missed day', () => {
    expect(missedSessions('2026-12-03', '2026-12-07', ['2026-12-04'])).toBe(0)
  })
  it('a run dated after today never goes negative', () => {
    expect(missedSessions('2026-12-08', '2026-12-04', [])).toBe(0)
  })
})

describe('the brain chip for an old run', () => {
  it('says the run is old, with its day, and is not "up to date"', () => {
    const c = statusChip('live', { runAt: '20 Nov, 18:05', runDay: '2026-11-20', missedDays: 9 })
    expect(c.label).toBe('Brain: old run, 20 Nov')
    expect(c.label).not.toMatch(/up to date/i)
    expect(c.ok).toBe(false)
    expect(c.title).toContain('9 trading days have passed without a newer finished run')
  })
  it('one missed day reads in the singular', () => {
    expect(statusChip('live', { runDay: '2026-12-03', missedDays: 1 }).title).toContain('1 trading day has passed')
  })
  it('a current run still says up to date; no missed days leaves the old wording alone', () => {
    expect(statusChip('live', { runDay: '2026-12-03', missedDays: 0 }).label).toBe('Brain: up to date')
    expect(statusChip('live').label).toBe('Brain: up to date')
  })
  it('old and unable to refresh says both in the title', () => {
    const c = statusChip('live', { runDay: '2026-11-20', missedDays: 3, refreshFailing: true })
    expect(c.label).toBe('Brain: old run, 20 Nov')
    expect(c.title).toContain("can't be reached")
  })
  it('other states are untouched by an old run', () => {
    expect(statusChip('no-run', { missedDays: 5 }).label).toBe('Brain: no run yet')
  })
})
