// #242: "why not TRADE" is worked out once, on the server (`why_not` on each decision). Every screen shows what the
// server sent. To prove that, each decision here carries stored reasons that the old local rules would read as
// "below the buy level", while the server says something else: the screen must show the server's answer.
import { renderToString as rawRender } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { BrainDecision } from '../api/types'
import IdeaCard from './beginner/IdeaCard'
import { stopOf } from './brainSteps'
import { ideaChange, type BrainChangeRow, type BrainChangeSide } from './changes'
import { WhyNotTradeView } from './IdeaExplain'
import { ACTIONABLE } from './recommendationFixtures'
import { WhyNoTrade } from './stockParts'
import { oneReason, stoppedByRoom } from './today/answerRules'
import { whyNotTrade, type WhyItem } from './whyNotTrade'

const renderToString = (el: Parameters<typeof rawRender>[0]) => rawRender(el).replace(/<!-- -->/g, '')

const LOCAL_READS_THIS_AS_BELOW_BUY_LEVEL = ['Model score 41% is below the buy level 55%.']
const FROM_SERVER: WhyItem[] = [
  { kind: 'risk_no_room', text: 'SERVER SAYS: the safety check had no room.', detail: null },
]

const decision = (over: Partial<BrainDecision> = {}): BrainDecision => ({
  id: 1,
  run_id: 'r1',
  symbol: 'HDFCBANK',
  kind: 'idea',
  recommendation: ACTIONABLE,
  word: 'WATCH',
  reasons: LOCAL_READS_THIS_AS_BELOW_BUY_LEVEL,
  entry_low: null,
  entry_high: null,
  target: null,
  stop: null,
  qty: 0,
  horizon_days: 15,
  confidence: 0.41,
  evidence_text: null,
  downgraded_from: null,
  downgrade_reason: null,
  overruled_word: null,
  overrule_reason: null,
  overruled_by: null,
  overruled_at: null,
  why_not: FROM_SERVER,
  ...over,
})

const side = (over: Partial<BrainChangeSide> = {}): BrainChangeSide => ({
  word: 'WAIT',
  brain_word: 'WAIT',
  overruled_word: null,
  overrule_reason: null,
  reasons: LOCAL_READS_THIS_AS_BELOW_BUY_LEVEL,
  downgraded_from: null,
  downgrade_reason: null,
  rank: 10,
  rank_of: 100,
  score_kind: 'model',
  recommendation: ACTIONABLE,
  ...over,
})

describe('one "why not TRADE" source', () => {
  it('whyNotTrade returns the server list as it is', () => {
    expect(whyNotTrade(decision())).toEqual(FROM_SERVER)
  })

  it('a decision WITH the field never uses the local map: a kind only the server could send comes back untouched', () => {
    const fromFuture = [{ kind: 'a_kind_the_local_map_has_never_heard_of', text: 'Newer server wording.', detail: 'x' }]
    expect(whyNotTrade(decision({ why_not: fromFuture as unknown as WhyItem[] }))).toBe(fromFuture)
  })

  it('an empty server list means nothing stored: it is not recomputed locally', () => {
    expect(whyNotTrade(decision({ why_not: [] }))).toEqual([])
  })

  it('an old decision without the field is still explained, by the local fallback', () => {
    const old = decision({ why_not: undefined })
    expect(whyNotTrade(old).map((i) => i.kind)).toEqual(['below_buy_level'])
  })

  it('the brain steps stop where the SERVER kind says (safety check = step 6), not where the local rules would', () => {
    const stop = stopOf(decision())
    expect(stop?.step).toBe(6)
    expect(stop?.why.text).toBe(FROM_SERVER[0]!.text)
  })

  it('What changed compares the server reasons of both days', () => {
    const now = side({ why_not: FROM_SERVER })
    const before = side({ why_not: [{ kind: 'weak_sector', text: 'Its industry group is not strong.', detail: null }] })
    const row: BrainChangeRow = { symbol: 'AAA', now, before, held_now: false }
    const c = ideaChange(row)
    expect(c.whyNow).toEqual(FROM_SERVER)
    expect(c.whyBefore[0]!.kind).toBe('weak_sector')
    expect(c.kind).toBe('reason') // the server kinds differ, the local reading of the stored lines would not
  })

  it('Today counts and words ideas by the server kind', () => {
    expect(stoppedByRoom([decision()])).toBe(1)
    expect(oneReason(decision())).toBe(FROM_SERVER[0]!.text)
  })

  it('the Why-not panel, the stock page card and the beginner idea card all show the server text', () => {
    expect(renderToString(<WhyNotTradeView decision={decision()} />)).toContain(FROM_SERVER[0]!.text)
    expect(
      renderToString(
        <MemoryRouter>
          <WhyNoTrade decision={decision()} />
        </MemoryRouter>,
      ),
    ).toContain(FROM_SERVER[0]!.text)
    expect(renderToString(<IdeaCard decision={decision()} money={undefined} />)).toContain(FROM_SERVER[0]!.text)
  })
})
