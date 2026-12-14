// R05-T06 Brain history view: which day a page shows. Days are YYYY-MM-DD on the India clock (IST), the same days the
// server stores its nightly runs under. Display only.

/** Today's date on the India clock, whatever the computer's own time zone. */
export function todayIst(now: Date = new Date()): string {
  // en-CA formats as YYYY-MM-DD.
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit', day: '2-digit' }).format(now)
}

/** A real calendar day before `today`, or null. Null means "today": show the live answer, never a stored read. */
export function pastDay(raw: string | null | undefined, today: string): string | null {
  if (!raw || !/^\d{4}-\d{2}-\d{2}$/.test(raw)) return null
  const d = new Date(`${raw}T00:00:00Z`)
  if (Number.isNaN(d.getTime()) || d.toISOString().slice(0, 10) !== raw) return null // e.g. 30 Feb
  return raw < today ? raw : null
}

/** "Thu, 10 Dec 2026": a day in plain words, the same on any computer clock. */
export function dayLabel(day: string): string {
  const d = new Date(`${day}T00:00:00Z`)
  if (Number.isNaN(d.getTime())) return day
  const part = (o: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat('en-GB', { ...o, timeZone: 'UTC' }).format(d)
  return `${part({ weekday: 'short' })}, ${part({ day: 'numeric' })} ${part({ month: 'short' })} ${part({ year: 'numeric' })}`
}
