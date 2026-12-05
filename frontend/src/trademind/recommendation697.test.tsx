// #697: a Brain idea is shown as a recommendation only when the server says `recommendation.actionable`.
// Never from the word (TRADE). A missing `recommendation` is not actionable. Holdings are unchanged.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it } from 'vitest'

import type { BrainDecision, BrainRun, TradingRulesDto } from '../api/types'
import IdeaCard from './beginner/IdeaCard'
import MoneyAtStake from './beginner/MoneyAtStake'
import { brainSteps } from './brainSteps'
import { CaseAnalysis } from './CaseAnalysis'
import { HorizonFlags, horizonFlags } from './horizonFlags'
import { HORIZONS } from './horizons'
import { IdeaPlanCell } from './IdeasTable'
import Today from './pages/Today'
import { EXPERIMENT_LABEL, experimentNote, isActionable, predictionHorizon } from './recommendation'
import { ACTIONABLE, EXPERIMENT, HOLDING_REC } from './recommendationFixtures'
import { SwingPicksHero } from './today/SwingPicks'
import { scoreVsPlan } from './scoreVsPlan'
import { PlanLadder, WhyNoTrade, moneyLine, wordSayFor } from './stockParts'
import { setTradingRules } from './tradingRules'

const text = (html: string) => html.replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/&#x27;/g, "'").replace(/\s+/g, ' ')

const dec = (over: Partial<BrainDecision> = {}): BrainDecision =>
  ({
    id: 1, run_id: 'r1', symbol: 'INFY', kind: 'idea', word: 'TRADE', reasons: ['Trend is up'], entry_low: 100, entry_high: 102,
    target: 108, stop: 96, qty: 10, horizon_days: 15, plan_horizon_days: 15, prediction_horizon_days: 5, confidence: 0.7,
    honest_score: { status: 'measured', honest_chance: 0.4 } as BrainDecision['honest_score'], evidence_text: null,
    downgraded_from: null, downgrade_reason: null, overruled_word: null, overruled_by: null, overrule_reason: null,
    overruled_at: null, recommendation: ACTIONABLE, ...over,
  }) as BrainDecision

const experiment = (over: Partial<BrainDecision> = {}) => dec({ recommendation: EXPERIMENT, qty: null, ...over })
const noRec = (over: Partial<BrainDecision> = {}) => {
  const d = dec(over)
  delete d.recommendation
  return d
}
const holding = () => dec({ kind: 'holding', word: 'HOLD', recommendation: HOLDING_REC })

const RUN = { banner: { mode: 'NORMAL' }, quality: { overall: null, stale: [] }, situations: [], decisions: [] } as unknown as BrainRun
const card = (d: BrainDecision, extra: object = {}) =>
  text(renderToString(<MemoryRouter><IdeaCard decision={d} actions={<button>Paper buy</button>} {...extra} /></MemoryRouter>))

describe('helpers', () => {
  it('actionability comes only from recommendation.actionable, never the word', () => {
    expect(isActionable(dec())).toBe(true)
    expect(isActionable(dec({ word: 'TRADE', recommendation: EXPERIMENT }))).toBe(false)
    expect(isActionable(noRec())).toBe(false)
    expect(isActionable(dec({ word: 'WATCH', recommendation: ACTIONABLE }))).toBe(true)
    expect(isActionable(holding())).toBe(true)
  })
  it('the note is the plain label plus the first reason', () => {
    expect(experimentNote(experiment())).toEqual({ label: EXPERIMENT_LABEL, reason: EXPERIMENT.reasons[0]!.text })
    expect(experimentNote(noRec()).reason).toMatch(/not a recommendation/)
  })
  it('the score horizon is read from the data', () => {
    for (const h of [5, 10, 15]) expect(predictionHorizon(dec({ prediction_horizon_days: h }))).toBe(h)
    expect(predictionHorizon(dec({ prediction_horizon_days: null }))).toBeNull()
    expect(predictionHorizon(noRec({ prediction_horizon_days: undefined }))).toBeNull()
  })
})

describe('IdeaCard (Today, Discover, Opportunities)', () => {
  it('an actionable recommendation shows its action, plan and shares', () => {
    const t = card(dec(), { plan: { available: false, why: 'x' } })
    expect(t).toContain('Paper buy')
    expect(t).toContain('Shares (paper account): 10')
    expect(t).toContain('Plan target')
    expect(t).not.toContain(EXPERIMENT_LABEL)
  })
  it('a research experiment shows the label and reason, no action, no shares', () => {
    const t = card(experiment())
    expect(t).toContain(EXPERIMENT_LABEL)
    expect(t).toContain(EXPERIMENT.reasons[0]!.text)
    expect(t).not.toContain('Paper buy')
    expect(t).not.toContain('Shares')
    expect(t).not.toMatch(/Buy zone/)
    expect(t).not.toMatch(/Estimated chance/)
  })
  it('even with a qty sent, an experiment shows no size', () => {
    expect(card(experiment({ qty: 12 }))).not.toContain('Shares')
  })
  it('a missing recommendation is treated as not actionable', () => {
    const t = card(noRec())
    expect(t).toContain(EXPERIMENT_LABEL)
    expect(t).not.toContain('Paper buy')
  })
  it('a holding is unchanged', () => {
    const t = card(holding())
    expect(t).not.toContain(EXPERIMENT_LABEL)
    expect(t).toContain('Paper buy')
  })
})

describe('Today swing picks', () => {
  const run = (decisions: BrainDecision[]) =>
    ({ run_id: 'r1', kind: 'nightly', as_of: '2026-10-22', live: true, started_at: '2026-10-22T13:20:00Z', banner: { mode: 'NORMAL', headline: 'Steady.' },
      book: 'bot', modules: {}, quality: { overall: null, stale: [] }, sectors: [], situations: [], portfolio: {}, decisions }) as unknown as BrainRun
  const page = (r: BrainRun) => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    client.setQueryData(['brainLatest', 'nightly'], r)
    client.setQueryData(['plan'], { unrestricted: false, can_manage_plans: false, can_see_real_account: false, features: ['trademind'] })
    return text(renderToString(<QueryClientProvider client={client}><MemoryRouter initialEntries={['/trademind']}><Today /></MemoryRouter></QueryClientProvider>))
  }
  it('an experiment is a research idea with plan levels, not a pick', () => {
    const t = page(run([experiment({ symbol: 'EXPA' })]))
    expect(t).toContain(EXPERIMENT_LABEL)
    expect(t).toContain('Plan target')
    expect(t).not.toContain('Position size')
    expect(t).not.toMatch(/Shares \(paper account\)/)
  })
  it('an actionable pick has no experiment label and keeps its position size', () => {
    const t = page(run([dec({ symbol: 'ACTA' })]))
    expect(t).not.toContain(EXPERIMENT_LABEL)
    expect(t).toContain('Position size')
  })
  it('the hero heading follows the data', () => {
    const hero = (r: BrainRun) => text(renderToString(<MemoryRouter><SwingPicksHero run={r} win="15d" onWin={() => {}} /></MemoryRouter>))
    expect(hero(run([experiment()]))).toContain('Today’s research ideas')
    expect(hero(run([dec()]))).toContain('Today’s Swing Picks')
    expect(hero(run([noRec()]))).toContain('Today’s research ideas')
  })
})

describe('stock page parts', () => {
  it('the plan ladder is illustrative and says plan for an experiment, normal for a recommendation', () => {
    const e = renderToString(<PlanLadder decision={experiment()} />)
    expect(e).toContain('data-illustrative="true"')
    expect(text(e)).toContain('Plan target')
    expect(text(e)).toContain('Plan stop')
    expect(text(e)).toContain('not a forecast')
    expect(renderToString(<PlanLadder decision={dec()} />)).not.toContain('data-illustrative')
  })
  it('why-no-trade explains an experiment even though the word is TRADE, and stays empty for a recommendation', () => {
    expect(text(renderToString(<WhyNoTrade decision={experiment()} />))).toContain(EXPERIMENT.reasons[0]!.text)
    expect(renderToString(<WhyNoTrade decision={dec()} />)).toBe('')
  })
  it('the headline never says "Buy it" for an experiment', () => {
    expect(wordSayFor(experiment(), 'TRADE')).toContain(EXPERIMENT_LABEL)
    expect(wordSayFor(dec(), 'TRADE')).toBe('Buy it, with the usual plan.')
  })
  it('plan arithmetic is worded as plan, not as an expected or predicted gain', () => {
    const m = moneyLine({ q4_money: { available: true, why: null, answer: 'a', loss_if_stop: 100, gain_if_target: 200 } } as never)
    expect(m).toContain('plan target')
    expect(m).toContain('not a forecast')
    expect(m).not.toMatch(/expected|predicted|to make about/i)
    const mo = text(renderToString(<MoneyAtStake value={{ available: true, why: null, invested: 1000, loss_if_stop: 40, gain_if_target: 80, gain_if_half_out: 60 }} />))
    expect(mo).toContain('plan target')
    expect(mo).not.toMatch(/expected|predicted/i)
  })
})

describe('case analysis', () => {
  const html = (d: BrainDecision) => text(renderToString(<CaseAnalysis decision={d} run={RUN} />))
  it('labels every scenario line and the reward as plan', () => {
    const t = html(dec())
    expect(t).toContain('Plan levels, not a forecast')
    expect(t).toContain('Plan target')
    expect(t).toContain('Plan stop')
    expect(t).toContain('plan arithmetic, not a forecast')
    expect(t).not.toContain('Aim to make')
    expect(t).not.toMatch(/expected|predicted/i)
  })
  it('an experiment is headed as one and is never "Why the AI says BUY"', () => {
    const t = html(experiment())
    expect(t).toContain('A research experiment, not a recommendation')
    expect(t).not.toContain('Why the AI says BUY')
  })
})

describe('ideas table plan cell', () => {
  it('a recommendation reads Buy, an experiment reads Plan zone, both label plan levels', () => {
    const r = text(renderToString(<IdeaPlanCell d={dec()} />))
    const e = text(renderToString(<IdeaPlanCell d={experiment()} />))
    expect(r).toContain('Buy')
    expect(e).toContain('Plan zone')
    expect(e).not.toMatch(/Buy/)
    for (const t of [r, e]) {
      expect(t).toContain('Plan target')
      expect(t).toContain('Plan stop')
    }
  })
})

describe('score horizon comes from the data (M4)', () => {
  it.each([5, 10, 15])('flags the %i-day window as the score window', (h) => {
    const f = horizonFlags(h)
    expect(f.filter((x) => x.state === 'score').map((x) => x.horizon)).toEqual([h])
  })
  it('null says score horizon not recorded and marks no window as the score', () => {
    expect(horizonFlags(null).every((x) => x.state === 'unavailable')).toBe(true)
    expect(renderToString(<HorizonFlags scoreHorizon={null} />)).toContain('Score horizon not recorded')
    expect(renderToString(<HorizonFlags />)).toContain('Score horizon not recorded')
    expect(renderToString(<HorizonFlags scoreHorizon={10} />)).not.toContain('Score horizon not recorded')
  })
  it('score-vs-plan names the idea’s own window or says it is not recorded', () => {
    expect(scoreVsPlan(10)).toContain('10-day')
    expect(scoreVsPlan(15)).toContain('15-day')
    expect(scoreVsPlan(null)).toContain('Score horizon not recorded')
    expect(scoreVsPlan(5)).toContain('plan target')
  })
  it('the step-by-step decision text uses the idea’s window and never says Buy it for an experiment', () => {
    const step7 = (d: BrainDecision) => brainSteps(d, RUN, false).find((s) => s.n === 7)!.line
    expect(step7(experiment())).toContain(EXPERIMENT_LABEL)
    expect(step7(experiment({ prediction_horizon_days: null }))).toContain('Score horizon not recorded')
    expect(step7(dec())).toContain('Buy it')
    expect(step7(dec({ prediction_horizon_days: 10 }))).toContain('10-day score')
  })
})

describe('horizons use the served validation (M2)', () => {
  const base: TradingRulesDto = {
    research: { version: 'v', sha256: 's', horizons: [
      { horizon: 5, target_pct: 0.02, stop_pct: 0.04, half_out_pct: null, max_sessions: 5, research_only: false },
      { horizon: 10, target_pct: 0.06, stop_pct: 0.035, half_out_pct: null, max_sessions: 10, research_only: true },
      { horizon: 15, target_pct: 0.08, stop_pct: 0.04, half_out_pct: 0.05, max_sessions: 15, research_only: true },
    ] },
    brain_plan: { target_pct: 0.08, stop_pct: 0.04, half_out_pct: 0.05, max_sessions: 15 },
    risk_limits: { max_drawdown_pct: 0.15 },
    trial: { start: '2026-10-14', min_sessions: 15, sessions_so_far: 0 },
    calendar: { holidays: [] },
  }
  const model = { model_name: 'm', model_version: '1', model_id: 1, horizon_days: 15, label_kind: 'k', target_pct: 0.08, stop_pct: 0.04,
    policy_code: 'p', evidence_path: 'e', evidence_sha256: 'x', approved_on: '2026-12-05' }
  afterEach(() => setTradingRules(null))
  const fifteen = () => HORIZONS.find((h) => h.id === '15d')!

  it('falls back to not validated when the server sends nothing', () => {
    setTradingRules(base)
    expect(fifteen().validation).toBe('experimental')
    expect(fifteen().availabilityText).not.toMatch(/Validated/)
  })
  it('says not validated when the server says so', () => {
    setTradingRules({ ...base, horizon_validation: { '5': 'not_validated', '10': 'not_validated', '15': 'not_validated' }, validated_models: [] })
    expect(fifteen().validation).toBe('experimental')
  })
  it('shows validated only when the server says validated and names a model', () => {
    setTradingRules({ ...base, horizon_validation: { '5': 'not_validated', '10': 'not_validated', '15': 'validated' }, validated_models: [model] })
    expect(fifteen().validation).toBe('validated')
    expect(fifteen().availabilityText).toMatch(/Validated/)
    setTradingRules({ ...base, horizon_validation: { '5': 'not_validated', '10': 'not_validated', '15': 'validated' }, validated_models: [] })
    expect(fifteen().validation).toBe('experimental')
  })
})
