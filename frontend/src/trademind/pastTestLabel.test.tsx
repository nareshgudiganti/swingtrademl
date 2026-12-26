// TM-046 D2: wherever past-test evidence is shown, the server's one sentence is shown with it; where none is
// shown (no label sent, live practice results) nothing is added. Fictional demo data only.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { BrainDecision, BrainRun } from '../api/types'
import IdeaCard from './beginner/IdeaCard'
import { brainSteps } from './brainSteps'
import { CaseAnalysis, ModelEvidence } from './CaseAnalysis'
import HoldingIntelLine from './HoldingIntelLine'
import { chanceTitle, TrackRecord } from './honest'
import { BrainRow } from './ObservatoryStockTrace'
import { ScoreBandsView } from './pages/Observatory'
import { WhatAISees } from './pages/StockAnalysis'
import { PositionTrailView } from './PaperPositionTrail'
import { ACTIONABLE } from './recommendationFixtures'
import ResearchOutcomes from './ResearchOutcomes'
import { EVIDENCE_TEXT } from './intelLabels'
import { IntelCollectionView } from './StockIntelPanel'
import { explainLines } from './ScoreExplainBox'
import { stepDetail } from './stepDetails'
import Dashboard from './today/swingPicksTestPage'

// the sentence is set by the backend; the screens print whatever it sends
const NOTE = 'Past test only. The stock list was not recorded on those days, so this is not proof of how the score performs.'
const LABEL = { research_status: 'diagnostic_only', research_note: NOTE }

const measured = (label: object) => ({
  status: 'measured', honest_chance: 0.21, rule: '+8% target before the -4% stop, within 15 trading days',
  track_record: { enough_evidence: true, n: 500, hit_rate: 0.2, windows: 6, text: 'Of 500 ideas, 20% reached it.' },
  ...label,
})
const dec = (label: object = LABEL): BrainDecision =>
  ({
    id: 1, run_id: 'r', symbol: 'DEMO', kind: 'idea', recommendation: ACTIONABLE, word: 'TRADE', reasons: [], entry_low: 98,
    entry_high: 102, target: 108, stop: 96, qty: 5, horizon_days: 15, confidence: 0.83, honest_score: measured(label),
    evidence_text: null, downgraded_from: null, downgrade_reason: null, overruled_word: null, overrule_reason: null,
    overruled_by: null, overruled_at: null, what_would_change: [], checks: null,
  }) as unknown as BrainDecision
const run = (d: BrainDecision) =>
  ({
    run_id: 'r', kind: 'nightly', as_of: '2026-10-16', live: true, status: 'done', started_at: '2026-10-16T10:20:00Z',
    banner: { mode: 'NORMAL', headline: null }, book: 'bot', modules: {}, quality: { overall: null, stale: [] },
    sectors: [], situations: [], portfolio: {}, counts: {}, decisions: [d],
  }) as unknown as BrainRun

const text = (html: string) =>
  html.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/&#x27;|&apos;/g, "'").replace(/\s+/g, ' ')
function draw(node: ReactNode, seed?: (c: QueryClient) => void): string {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  seed?.(client)
  return text(renderToString(<QueryClientProvider client={client}><MemoryRouter>{node}</MemoryRouter></QueryClientProvider>))
}
const count = (s: string) => s.split('Past test only.').length - 1

const scoreSurfaces: [string, (d: BrainDecision) => string][] = [
  ['the track record', (d) => draw(<TrackRecord decision={d} />)],
  ['the chance tooltip', (d) => chanceTitle(d)],
  ['the idea card', (d) => draw(<IdeaCard decision={d} />)],
  ['the past-cases step', (d) => brainSteps(d, run(d)).map((s) => s.line).join(' ')],
  ['the past-cases step detail', (d) => stepDetail(d, run(d), 4).bullets.map((b) => b.text).join(' ')],
  ['the similar-cases card', (d) => draw(<CaseAnalysis decision={d} run={run(d)} />)],
  ['how far the score can be trusted', (d) => draw(<ModelEvidence decision={d} />)],
  ['what the AI sees', (d) => draw(<WhatAISees decision={d} run={run(d)} />)],
  ['Swing Picks', (d) => draw(<Dashboard />, (c) => c.setQueryData(['brainLatest', 'nightly'], run(d)))],
]

describe('the score card carries the past-test label', () => {
  it.each(scoreSurfaces)('%s shows it when sent, and nothing when not', (_name, show) => {
    expect(count(show(dec()))).toBeGreaterThan(0)
    expect(count(show(dec({})))).toBe(0)
  })

  it('changes no number', () => {
    for (const [, show] of scoreSurfaces) {
      expect(show(dec()).replace(/\D/g, '')).toBe(show(dec({})).replace(/\D/g, ''))
    }
  })
})

const record = (label: object) => ({
  source: 'horizon_record', provenance: { table: 'horizon_records', id: 1, scored_at: null }, session_date: '2026-12-01',
  horizon_days: 15, decision: 'WATCH', decision_hidden: false, score: 0.6, model: { id: 1, name: 'demo', version: 'v1' },
  research_only: false, evidence_status: 'available', actionable: true, label: 'x', lifecycle: { state: 'completed' }, ...label,
})
const stock = (label: object) => ({
  identity: { security_id: 7, symbol: 'DEMO' },
  horizons: { '15': { status: 'ok', latest: record(label), brain_latest: null } },
})

const evidenceSurfaces: [string, (label: object) => string][] = [
  ['how this score was made', (l) => explainLines(record(l) as never).join(' ')],
  ['a held stock', (l) => draw(<HoldingIntelLine symbol="DEMO" intel={{ ready: true, bySymbol: new Map([['DEMO', stock(l)]]) as never, byId: new Map() }} />)],
  ['the readings table on Discover', (l) => draw(<IntelCollectionView data={{ as_of: '2026-12-01', filters: { horizons: [15], session: null, state: null }, total: 2, audience: 'owner', limitations: [], stocks: [stock(l), { ...stock(l), identity: { security_id: 8, symbol: 'DEMOB' } }] } as never} />)],
  ['finished research results', (l) => draw(<ResearchOutcomes />, (c) => c.setQueryData(['stock-intel-finished'], { stocks: [stock(l)] }))],
  ["the Brain's assessment", (l) => draw(<BrainRow b={{ ...record(l), source: 'brain_horizon_decision' } as never} />)],
  ['one paper position', (l) => draw(<PositionTrailView h={{
    portfolio: 'demo', security_id: 7, symbol: 'DEMO', opened_on: '2026-12-01', closed_on: null, state: 'open', horizon_days: 15,
    run_model: { name: 'demo', version: 'v1' }, profile_read: true, note: '',
    days: [{ date: '2026-12-02', events: [], mark: null, model: null, brain: null, inputs_complete: true, brain_day: null,
      evidence: { status: 'available', registry_role: null, research_config_sha256: null, from: 'horizon_record', ...l } }],
  } as never} />)],
]

describe('a "measured evidence" status carries the past-test label', () => {
  it.each(evidenceSurfaces)('%s shows it when sent, and nothing when not', (_name, show) => {
    expect(count(show(LABEL))).toBe(1)
    expect(count(show({}))).toBe(0)
  })
})

describe('the evidence badge', () => {
  it('says measured, never proven, for evidence from past tests', () => {
    expect(EVIDENCE_TEXT.available).toBe('Measured on past data')
    // only the "no proof" wordings may use the word
    expect(EVIDENCE_TEXT.missing).toBe('No proof on record')
    expect(EVIDENCE_TEXT.unvalidated).toBe('Tested, not proven')
  })
})

describe('Observatory score bands', () => {
  const bands = [{ band: '0%-30%', ideas: 10, finished: 10, hit_rate: 0.2 }]
  const data = (label: object) => ({
    question: 'q', rule: 'r', trial_start: '2026-10-14',
    development: { source: 's', period: 'demo period', note: 'n', bands, ...label },
    live: [{ period: 'before_trial' as const, from: 'a', to: 'b', label: 'Before the trial.', sealed: false, bands }],
  })

  it('labels the past-data table once, above its bars, and not the live results', () => {
    const html = draw(<ScoreBandsView data={data(LABEL)} />)
    expect(count(html)).toBe(1)
    expect(html.indexOf('Past test only.')).toBeGreaterThan(html.indexOf('Tested on past data'))
    expect(html.indexOf('Past test only.')).toBeLessThan(html.indexOf('Before the trial'))
    expect(count(draw(<ScoreBandsView data={data({})} />))).toBe(0)
  })
})
