import type { BrainDecision } from '../api/types'
import { isExperiment } from './recommendation'
import { planDays, stopText, targetText } from './tradingRules'

/** What an idea's score really meant on days the model had not seen (the API's `honest_score`).
 *  The raw model score is a ranking, never shown as a chance. */
export const chancePercent = (d: BrainDecision): number | null => {
  // #697: an idea the server does not call a recommendation never shows a chance: it would read as a prediction.
  if (d.kind === 'idea' && isExperiment(d)) return null
  const h = d.honest_score
  return h && h.honest_chance != null ? Math.round(h.honest_chance * 100) : null
}

export const chanceText = (d: BrainDecision): string => {
  const p = chancePercent(d)
  return p == null ? '—' : `~${p}%`
}

/** What an estimated chance is a chance of, in plain English, as short visible text: a phone has no tooltip, so
 *  the scale cannot live only in `chanceTitle`. Read from the rule the server sent (h.rule); the 15-day text is the
 *  fallback when it sent none. Empty when there is no measured chance, so none of it ever shows without one. */
const fallbackScale = () =>
  `aims for ${targetText()} target before the ${stopText()} stop, within ${planDays()} trading days (${planDays()}-day trial)`

export const chanceScale = (d: BrainDecision): string => {
  if (chancePercent(d) == null) return ''
  const rule = d.honest_score?.rule
  // the server writes "-4%" with a hyphen; the screen writes a real minus
  return rule ? `aims for ${rule.replace(/-(?=\d)/g, '−')} (trial)` : fallbackScale()
}

export const chanceTitle = (d: BrainDecision): string => {
  const h = d.honest_score
  if (!h) return 'No score for this stock.'
  if (h.status === 'not_measured' || h.status === 'unverified') return h.note ?? 'No measured chance for this model.'
  return `The Brain's ${planDays()}-day trial estimate: chance of ${targetText()} before ${stopText()} within ${planDays()} trading days, from how this score did on days the model had not seen. ${h.track_record?.text ?? ''} ${h.research_note ?? ''}`.trim()
}

/** The server's past-test sentence (D2) for the first of these ideas that shows a chance; '' when none does. */
export const pastTestNote = (ds: BrainDecision[]): string =>
  ds.find((d) => !isExperiment(d) && chancePercent(d) != null && d.honest_score?.research_note)?.honest_score?.research_note ?? ''

/** Plain-English track record under an idea: how often similar ideas really worked. */
export function TrackRecord({ decision }: { decision: BrainDecision }) {
  const h = decision.honest_score
  if (!h) return null
  if (h.status === 'not_measured' || h.status === 'unverified') return <p className="tm-note">{h.note}</p>
  const tr = h.track_record
  return (
    <div className="tm-note" style={{ marginTop: '0.5rem' }}>
      {h.research_note && <p style={{ margin: '0 0 0.25rem' }}>{h.research_note}</p>}
      {tr?.enough_evidence ? (
        <p style={{ margin: 0 }}>{tr.text}</p>
      ) : (
        <p style={{ margin: 0 }}>Too few comparable past ideas to quote a hit rate.</p>
      )}
      {h.rule && (
        <p style={{ margin: '0.25rem 0 0' }}>
          Rule: {h.rule}. {h.caveat}
        </p>
      )}
      {h.note && <p style={{ margin: '0.25rem 0 0' }}>{h.note}</p>}
      <p style={{ margin: '0.25rem 0 0' }}>
        TradeMind still ranks and decides using the model’s ranking score. The estimated chance and track
        record above are for your information; they do not change the decision.
      </p>
    </div>
  )
}
