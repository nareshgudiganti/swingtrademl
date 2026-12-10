// How my saved ideas turned out: shows exactly what the server recorded, never a cause, never a made-up outcome.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { SavedIdeaOutcome, SavedIdeaOutcomeKind, SavedIdeaOutcomes } from '../api/types'
import SavedIdeaOutcomesCard, { evidenceText, HISTORICAL_LABEL, SavedIdeaOutcomesView } from './SavedIdeaOutcomes'

const base = (kind: SavedIdeaOutcomeKind, over: Partial<SavedIdeaOutcome> = {}): SavedIdeaOutcome => ({
  symbol: `S${kind.slice(0, 3).toUpperCase()}`,
  security_id: 1,
  name: 'Fictional Ltd',
  saved_on: '2026-10-01',
  removed_on: null,
  source: 'manual',
  outcome: kind,
  label: kind,
  resolved_on: null,
  day_number: null,
  return_pct: null,
  entry_price: 100,
  entry_source: 'added_close',
  missing_days: null,
  detail: null,
  evidence_at_save: { found: false, reason: 'The app had not recommended this stock in the 5 trading days before the buy.', brain: null, signal: null },
  ...over,
})

const DATA: SavedIdeaOutcomes = {
  as_of: '2026-12-09',
  grading_rule: { stop_pct: -4, target_pct: 8, horizon_days: 15, source: 'the Groww tracker’s plan rule' },
  counts: { target_hit: 1, stop_hit: 1, time_expired: 1, incomplete: 1, pending: 1 },
  items: [
    base('target_hit', { resolved_on: '2026-10-07', day_number: 5, return_pct: 8.5 }),
    base('stop_hit', { resolved_on: '2026-10-05', day_number: 3, return_pct: -4.5 }),
    base('time_expired', { resolved_on: '2026-10-21', day_number: 15, return_pct: 1.0 }),
    base('incomplete', { detail: '1 price day(s) inside the 15 days are missing, so the outcome cannot be told.' }),
    base('pending', { return_pct: 2.0 }),
  ],
  note: 'This shows what was recorded after each idea was saved, by the app’s own plan rule. It does not say why it turned out that way.',
}
const text = (html: string) => html.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ')

describe('how my saved ideas turned out', () => {
  it('carries the historical-research label in its exact words, with or without rows', () => {
    const words = 'These are historical research outcomes, worked out from daily closing prices. They are not validated predictions. They are kept apart from any synthetic or simulated evidence, which is never counted here.'
    expect(HISTORICAL_LABEL).toBe(words)
    expect(text(renderToString(<SavedIdeaOutcomesView data={DATA} />))).toContain(words)
    expect(text(renderToString(<SavedIdeaOutcomesView data={{ ...DATA, items: [] }} />))).toContain(words)
  })

  it('shows the five recorded outcomes with their own words', () => {
    const out = text(renderToString(<SavedIdeaOutcomesView data={DATA} />))
    for (const w of ['Target hit', 'Stop hit', 'Time ran out', 'Incomplete data', 'Not finished yet']) expect(out).toContain(w)
    expect(out).toContain('+8.5%')
    expect(out).toContain('−4.5%')
    expect(out).toContain('day 5')
    expect(out).toContain('so far') // a pending idea shows its return so far, not a result
  })

  it('counts every outcome apart and states the rule it was read by', () => {
    const out = text(renderToString(<SavedIdeaOutcomesView data={DATA} />))
    expect(out).toContain('Target hit: 1 · Stop hit: 1 · Time ran out: 1 · Incomplete data: 1 · Not finished yet: 1')
    expect(out).toContain('a 4% fall is a stop, a +8% rise is a target, and day 15 is when time runs out')
  })

  it('claims no cause', () => {
    const out = text(renderToString(<SavedIdeaOutcomesView data={DATA} />)).toLowerCase()
    for (const w of ['because', 'caused', 'due to', 'thanks to']) expect(out).not.toContain(w)
    expect(out).toContain('does not say why')
  })

  it('keeps the original plan and decision evidence from the day it was saved', () => {
    const ev = {
      found: true,
      reason: null,
      brain: {
        decision_id: 7, run_id: 'r1', published_at: '2026-09-30T16:00:00+05:30', word: 'TRADE', score: 0.71,
        plan: { entry_low: 99, entry_high: 101, target: 112, stop: 95, horizon_days: 15 }, reasons: ['Strong trend.'], research_experiment: false,
      },
      signal: null,
    }
    const line = evidenceText(ev)
    expect(line).toContain('Brain idea (TRADE, score 71)')
    expect(line).toContain('its plan: target ₹112, stop ₹95, 15 days')
    const research = evidenceText({ ...ev, brain: { ...ev.brain, research_experiment: true } })
    expect(research).toContain('a research experiment, not a recommendation')
    expect(research).not.toContain('(TRADE')
  })

  it('says so when nothing was recommended, instead of inventing evidence', () => {
    const out = text(renderToString(<SavedIdeaOutcomesView data={DATA} />))
    expect(out).toContain('The app had not recommended this stock')
  })

  it('an empty history says so', () => {
    const out = text(renderToString(<SavedIdeaOutcomesView data={{ ...DATA, items: [], counts: { target_hit: 0, stop_hit: 0, time_expired: 0, incomplete: 0, pending: 0 } }} />))
    expect(out).toContain('You have not saved any ideas yet')
  })

  it('the card renders from cached data, and shows nothing when the server has no such route', () => {
    const ok = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
    ok.setQueryData(['myWatchlistOutcomes'], DATA)
    expect(text(renderToString(<QueryClientProvider client={ok}><SavedIdeaOutcomesCard /></QueryClientProvider>))).toContain('How my saved ideas turned out')
    const none = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const html = renderToString(<QueryClientProvider client={none}><SavedIdeaOutcomesCard /></QueryClientProvider>)
    expect(html).toContain('How my saved ideas turned out') // still loading on first render: the heading is there, the table is not
    expect(html).not.toContain('saved-idea-table')
  })
})
