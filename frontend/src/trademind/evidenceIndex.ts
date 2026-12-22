// The owner's read-only Evidence index (V2-M05-T01 C1): the shape of /brain/observatory/evidence-index and the
// plain-English labels the page uses. Text only: nothing here runs, writes or judges anything.

export const NOT_RECORDED = 'Not recorded'

export interface EvidenceItem {
  what: string
  when: string
  period: string
  status: string
  where: string
  note: string
}

export interface EvidenceSection {
  id: 'verdicts' | 'ledger' | 'tools' | string
  title: string
  state: 'ok' | 'not_recorded'
  note: string
  built: string | null
  skipped_rows: number
  items: EvidenceItem[]
}

export interface EvidenceIndex {
  sections: EvidenceSection[]
  limits: string[]
}

/** One plain sentence under each section title: what the list is. */
export const SECTION_INTRO: Record<string, string> = {
  verdicts: 'Each claim the research has tested, and whether it was proved. Only reviewed results appear here.',
  ledger: 'Every stretch of past data that has been looked at, and what was decided from it. Looked-at data can no longer be used as a fair test.',
  tools: 'The research tools, what each one is for, and where its stored results are kept.',
}

/** The status column's heading per list. The ledger's text is a note, never a verdict: only the registry gives verdicts. */
export const STATUS_HEADING: Record<string, string> = {
  verdicts: 'Result',
  ledger: 'What it decided (ledger note)',
  tools: 'Freeze status',
}

export function skippedText(n: number): string {
  if (n <= 0) return ''
  return `${n} ${n === 1 ? 'row' : 'rows'} in the source file could not be read and ${n === 1 ? 'is' : 'are'} left out.`
}

export function orNotRecorded(v: string | null | undefined): string {
  return v && v.trim() ? v : NOT_RECORDED
}
