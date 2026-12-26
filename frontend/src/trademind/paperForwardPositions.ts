// The per-position day-by-day history of the forward paper Journal (E-c). Types of the owner-only read and the plain
// words for it. Display only: every number is stored; nothing is scored or filled in here.

export interface PositionRef {
  portfolio: string
  policy: string
  security_id: number
  symbol: string
  opened_on: string
  closed_on: string | null
  state: 'open' | 'finished'
}
export interface PositionList { positions: PositionRef[] }

export interface PositionModelLine {
  score: number
  source: 'score_ledger' | 'pick_record'
  name: string | null
  version: string | null
  /** 'run' when the score itself carried no model name and the run's model is shown instead. */
  name_from?: 'run'
}
export interface PositionBrainLine {
  score: number | null
  word: string
  state: string
  model: { id: number | null; name: string | null; version: string | null }
  stale: boolean
}
export interface PositionEvidenceLine {
  status: string
  registry_role: string | null
  research_config_sha256: string | null
  from: 'horizon_record' | 'brain_assessment'
  /** D2: the server's past-test sentence, only beside a status that quotes measured evidence. */
  research_status?: string
  research_note?: string
}
export interface PositionDay {
  date: string
  events: string[]
  mark: { qty: number; mark: number; value: number; half_done: boolean; stale: boolean } | null
  model: PositionModelLine | null
  brain: PositionBrainLine | null
  evidence: PositionEvidenceLine | null
  inputs_complete: boolean | null
  brain_day: { banner: string; approved_this_stock: boolean } | null
}
export interface PositionHistory extends PositionRef {
  horizon_days: number | null
  run_model: { name: string | null; version: string | null }
  profile_read: boolean
  days: PositionDay[]
  note: string
}

export const NOT_AVAILABLE = 'Not available'

const EVIDENCE_WORDS: Record<string, string> = {
  available: 'Measured evidence on file',
  unvalidated: 'Not validated',
  insufficient: 'Not enough evidence',
  missing: 'No evidence recorded',
  not_as_of: 'Not shown for past days: model evidence is current, not as of this day',
}
export const evidenceWords = (status: string) => EVIDENCE_WORDS[status] ?? status

export function modelWords(m: PositionModelLine | null): string {
  if (!m) return NOT_AVAILABLE
  const name = m.name ? `${m.name}${m.version ? ` ${m.version}` : ''}` : 'model not recorded'
  const how = m.source === 'pick_record' ? ' (stored with the pick)' : m.name_from === 'run' ? ' (the run\u2019s model)' : ''
  return `${m.score.toFixed(3)} · ${name}${how}`
}

export function brainWords(b: PositionBrainLine | null): string {
  if (!b) return NOT_AVAILABLE
  const model = b.model.name ? ` · ${b.model.name}${b.model.version ? ` ${b.model.version}` : ''}` : ''
  return `${b.score == null ? 'no score' : b.score.toFixed(3)} · ${b.word}${model}${b.stale ? ' (older assessment)' : ''}`
}

export function evidenceLine(e: PositionEvidenceLine | null, inputsComplete: boolean | null): string {
  const inputs = inputsComplete === false ? ' · some inputs were missing that day' : ''
  if (!e) return `${NOT_AVAILABLE}${inputs}`
  const role = e.registry_role ? ` · model role ${e.registry_role}` : ''
  return `${evidenceWords(e.status)}${role}${inputs}`
}
