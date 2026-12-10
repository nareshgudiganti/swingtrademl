import type { BrainDecision, BrainWhy } from '../api/types'
import { whyAsOf } from './whyAsOf'

/** Under a live WHY answer: when it was made, and (only when it differs) what last night said. */
export function WhyAsOfLines({ why, decision }: { why: BrainWhy | undefined; decision: BrainDecision | null | undefined }) {
  const { asOf, note } = whyAsOf(why, decision)
  if (!asOf && !note) return null
  return (
    <div data-part="why-as-of" style={{ marginBottom: '0.6rem' }}>
      {asOf && <p className="tm-dim" style={{ margin: 0 }}>{asOf}</p>}
      {note && <p className="tm-dim" style={{ margin: 0 }}>{note}</p>}
    </div>
  )
}
