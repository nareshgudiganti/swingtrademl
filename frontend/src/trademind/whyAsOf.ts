import type { BrainDecision, BrainWhy } from '../api/types'

/** INT-06 E4: the WHY answer is a fresh live run, so it can differ from last night's stored decision. These are the two plain lines a
 * screen shows under a live answer. Nothing here changes a decision. */
export interface WhyAsOf {
  /** "Answer as of now (14:32 IST)"; null when the server did not say when. */
  asOf: string | null
  /** Shown only when the stock was in last night's run and its word differs from this live word. */
  note: string | null
}

function timeIst(iso: string): string | null {
  const m = /T(\d{2}):(\d{2})/.exec(iso) // the server sends IST (+05:30) already: read the clock as written
  return m ? `${m[1]}:${m[2]}` : null
}

export function whyAsOf(why: Pick<BrainWhy, 'answered_as_of' | 'nightly'> | undefined, live: BrainDecision | null | undefined): WhyAsOf {
  const at = why?.answered_as_of ? timeIst(why.answered_as_of) : null
  const asOf = at ? `Answer as of now (${at} IST)` : null
  const night = why?.nightly?.word
  const liveWord = live ? (live.overruled_word ?? live.word) : null
  const note =
    night && liveWord && night !== liveWord
      ? `Last night’s decision was ${night}; this live answer may differ because prices moved.`
      : null
  return { asOf, note }
}
