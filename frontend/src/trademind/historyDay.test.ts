// R05-T06: the Brain history view picks a day on the India clock. Only a day before today asks the server for the
// stored answer; today, an empty box, a future day or a malformed value all mean "today's live answer".
import { describe, expect, it } from 'vitest'

import { dayLabel, pastDay, todayIst } from './historyDay'

describe('todayIst', () => {
  it('reads the day on the India clock, not the computer clock', () => {
    // 20:00 UTC on 13 Dec is 01:30 IST on 14 Dec.
    expect(todayIst(new Date('2026-12-13T20:00:00Z'))).toBe('2026-12-14')
    // 18:00 UTC on 13 Dec is 23:30 IST, still 13 Dec.
    expect(todayIst(new Date('2026-12-13T18:00:00Z'))).toBe('2026-12-13')
  })
})

describe('pastDay', () => {
  const today = '2026-12-14'
  it('keeps a real day before today', () => {
    expect(pastDay('2026-12-10', today)).toBe('2026-12-10')
    expect(pastDay('2025-01-31', today)).toBe('2025-01-31')
  })
  it('treats today, a future day, nothing, or a malformed value as today (null)', () => {
    expect(pastDay('2026-12-14', today)).toBeNull()
    expect(pastDay('2026-12-15', today)).toBeNull()
    expect(pastDay(null, today)).toBeNull()
    expect(pastDay('', today)).toBeNull()
    expect(pastDay('10/12/2026', today)).toBeNull()
    expect(pastDay('2026-02-30', today)).toBeNull()
    expect(pastDay('2026-12-10T00:00', today)).toBeNull()
  })
})

describe('dayLabel', () => {
  it('names the day in plain words, the same on any computer clock', () => {
    expect(dayLabel('2026-12-10')).toBe('Thu, 10 Dec 2026')
    expect(dayLabel('2026-01-01')).toBe('Thu, 1 Jan 2026')
  })
})
