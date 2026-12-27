// The owner's explainer (TM-064): fixed wording and small rules. The page is pages/Explainer.tsx.
// The server answers, refuses and picks the sources; this file only decides how that is shown.
import { ApiError } from '../api/client'
import type { MyCapabilities } from '../lib/capabilities'
import { formatDate } from '../lib/format'
import type { ExplainerAnswer } from './explainerTypes'

/** Is the explainer switched on? No answer from the server counts as off. The server enforces it on every call. */
export function explainerOn(caps: MyCapabilities | undefined): boolean {
  return caps?.capabilities?.['assistant.ask']?.allowed === true
}

/** Questions it understands, offered as buttons that only fill the box. backend/tests/test_assistant_ask.py asks each. */
export const EXAMPLE_QUESTIONS = [
  'What does WATCH mean?',
  'What are the trading rules?',
  'What is the market mode today?',
  'How does the brain work?',
  'What is practice mode?',
]

/** A stored day (no clock time) in words; read as that calendar day in any time zone. */
export const dayText = (day: string): string => formatDate(`${day}T00:00:00`)

/** An answer whose every sentence names a listed source. Anything else is not shown as an answer. */
export function fullyCited(a: ExplainerAnswer): boolean {
  const ids = new Set(a.sources.map((s) => s.id))
  return a.sentences.length > 0 && a.sentences.every((s) => ids.has(s.source))
}

/** Worth asking "was this helpful?": the explainer replied to the question itself. */
export function canRate(a: ExplainerAnswer): boolean {
  return a.status === 'answered' || a.status === 'refused' || a.status === 'unsupported'
}

export const SWITCHED_OFF = 'The explainer is switched off on this server.'

/** Fixed words for a failed call. The server's own text is not shown. */
export function askErrorText(error: unknown): string {
  const status = error instanceof ApiError ? error.status : 0
  if (status === 404) return SWITCHED_OFF
  if (status === 401) return 'You are signed out. Sign in again to ask a question.'
  if (status === 403) return 'The explainer is not available on this account.'
  return 'The question could not be answered right now. Nothing was changed. Please try again.'
}
