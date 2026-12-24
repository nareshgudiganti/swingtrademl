// The owner's read-only research journal (V2-M05-T02): the shape of /brain/observatory/research-journal and its
// plain-English words. Text only: nothing here runs, writes or judges anything.

export interface JournalSource {
  path: string
  quote: string
}

export interface JournalEntry {
  id: string
  date: string
  kind: string
  text: string
  data: string
  data_type: string
  period_from: string | null
  period_to: string | null
  validity: string
  validity_note: string
  sources: JournalSource[]
  valid: boolean
  problems: string[]
  withheld: boolean
}

export interface ResearchJournal {
  state: 'ok' | 'not_recorded'
  note: string
  entries: JournalEntry[]
  counts: { observation: number; limitation: number; invalid: number }
  limits: string[]
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

/** The page's answer, first: how many notes there are and whether any failed the checks. */
export function headline(c: ResearchJournal['counts']): string {
  return `${plural(c.limitation, 'limit of our data', 'limits of our data')} and ${plural(c.observation, 'thing observed', 'things observed')} in past research.`
}

export function failedText(n: number): string {
  if (n <= 0) return ''
  return `${plural(n, 'note', 'notes')} failed the checks. Do not rely on ${n === 1 ? 'it' : 'them'}.`
}

const DATA_TYPE: Record<string, string> = { historical: 'Past market data', synthetic: 'Made-up test data' }

export function coverText(e: JournalEntry): string {
  const period = e.period_from && e.period_to ? `${e.period_from} to ${e.period_to}` : ''
  return [DATA_TYPE[e.data_type] ?? 'Kind of data not recorded', period, e.data].filter(Boolean).join(' · ')
}

export function validityText(e: JournalEntry): string {
  const date = e.date || 'an unrecorded date'
  if (e.validity === 'as_recorded') return `Written down on ${date}. Not checked again since.`
  const word = e.validity === 'superseded' ? 'Replaced' : e.validity === 'withdrawn' ? 'Withdrawn' : 'Status not recorded'
  return `${word}. Written down on ${date}.${e.validity_note ? ` ${e.validity_note}` : ''}`
}

/** The groups on the page, in the order shown. A note that failed the checks is never mixed with the others. */
export function groups(entries: JournalEntry[]): { id: string; title: string; items: JournalEntry[] }[] {
  const good = entries.filter((e) => e.valid)
  return [
    { id: 'invalid', title: 'Failed the checks', items: entries.filter((e) => !e.valid) },
    { id: 'limitation', title: 'Limits of the data', items: good.filter((e) => e.kind === 'limitation') },
    { id: 'observation', title: 'What was observed', items: good.filter((e) => e.kind === 'observation') },
  ].filter((g) => g.items.length > 0)
}
