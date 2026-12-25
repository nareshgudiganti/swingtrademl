// The stock page's "How the brain thought about it" (new look): the brain's eight steps for one stock, built ONLY
// from what the brain stored on its latest run. Pure functions, no hooks.
//
// Honesty rules (owner decision 5, 2026-10-25): until the brain saves a reason at every step (#261, not built yet),
// a stock's record holds the reasons up to the step that stopped it. So:
//   * the step that stopped it is marked "Stopped here", with the stored reason in plain words;
//   * facts stored for the whole run (data check, market mode, the score) are shown for every stock;
//   * any other step after the stop says "Not recorded", never a guessed pass;
//   * the score is a ranking, never a chance of profit; step 8 (learning) only happens after an idea ends.

import type { BrainDecision, BrainRun, DecisionCheck } from '../api/types'
import { finalWord, shownWord, stockSituations } from './live'
import { EXPERIMENT_LABEL, experimentNote, isExperiment, predictionHorizon } from './recommendation'
import { scoreVsPlanShort } from './scoreVsPlan'
import { rankText, scorePoints, scoreRank } from './scoreText'
import { plan, stopText, targetText } from './tradingRules'
import { MARKET_LABEL, MARKET_PLAIN } from './vocab'
import { whyNotTrade, type WhyItem, type WhyKind } from './whyNotTrade'

export type StepState = 'ok' | 'warn' | 'stop' | 'word' | 'none' | 'later' | 'na'
export type BrainStep = { n: number; title: string; line: string; state: StepState; tag: string }

export const STEP_TITLES = [
  'Look at the data',
  'Read the market',
  'Recognise the situation',
  'Remember similar times',
  'Form an opinion',
  'Safety check',
  'Decide',
  'Learn from results',
] as const

/** The step whose stored reason holds the idea back (1-7), from the first "why not TRADE" reason. */
const STOP_STEP: Record<Exclude<WhyKind, 'owner_overrule' | 'other'>, number> = {
  no_price: 1,
  data_not_reliable: 1,
  careful_market_downtrend: 2,
  exchange_watch_list: 3,
  results_or_event: 3,
  weak_sector: 3,
  no_setup: 3,
  similar_cases_lost: 4,
  below_buy_level: 5,
  no_clear_signal: 5,
  weak_signals: 5,
  risk_no_room: 6,
  risk_not_approved: 6,
  buys_paused: 6,
  bad_plan: 7,
}

/** M07 writes this on approvals made while testing mode skipped the limits (backend m07_risk LIMITS_OFF_NOTE). */
const LIMITS_OFF = /switched off for testing/i

export const NOT_RECORDED = 'Not recorded for this stock: the brain keeps only the step that stopped it.'

// A function, not a constant: the plan's numbers come from the server (tradingRules.ts) after the app has loaded.
// #697: only an idea the server calls actionable reads as "Buy it"; anything else is a research experiment.
const wordPlain = (d: BrainDecision): Record<string, string> => ({
  TRADE:
    d.kind === 'idea' && isExperiment(d)
      ? `${EXPERIMENT_LABEL}. ${experimentNote(d).reason} Plan levels (${targetText()} plan target, ${stopText()} plan stop, out within ${plan().days} trading days) are shown for information, not as a forecast. ${scoreVsPlanShort(predictionHorizon(d))}`
      : `Buy it, with the Brain's ${plan().days}-day plan (${targetText()} plan target, ${stopText()} plan stop, out within ${plan().days} trading days). ${scoreVsPlanShort(predictionHorizon(d))}`,
  WATCH: 'Not a BUY today. Keep an eye on it.',
  WAIT: 'Nothing to do today.',
  AVOID: 'Stay away for now.',
  HOLD: 'Keep it: the plan is working.',
  MONITOR: 'Keep it, but watch it closely.',
  REDUCE: 'Sell some.',
  EXIT: 'Sell it all.',
})

/** Where the brain stopped this idea, and why: null for a TRADE or when nothing stored says why. */
export function stopOf(d: BrainDecision, owner = true): { step: number; why: WhyItem } | null {
  const brain = whyNotTrade(d).filter((w) => w.kind !== 'owner_overrule')
  const first = brain[0]
  if (!first) return null
  const kind = first.kind
  const step = kind === 'other' || kind === 'owner_overrule' ? 7 : STOP_STEP[kind]
  // The owner's own page runs without the account safety step too (the stock-level answer is what is shown): when
  // the only thing that held the idea back was the account's room, the stock itself passed every check.
  if (!owner && d.stock_verdict_restored) return null
  // A customer has no account safety step: a safety refusal is shown where the brain decided (step 7).
  return { step: !owner && step === 6 ? 7 : step, why: first }
}

/** `owner` is false for everyone but the account owner: they get seven steps, without the account safety step.
 * true keeps the owner's view exactly as before. */
export function brainSteps(d: BrainDecision, run: BrainRun, owner = true): BrainStep[] {
  const stop = stopOf(d, owner)
  const stopAt = stop?.step ?? 99
  const after = (n: number) => n > stopAt
  const word = owner ? finalWord(d) : shownWord(d)
  const steps: BrainStep[] = []
  const push = (n: number, line: string, state: StepState, tag: string) =>
    steps.push({ n, title: STEP_TITLES[n - 1]!, line, state, tag })
  const stopped = (n: number) => push(n, stop!.why.text, 'stop', 'Stopped here')

  // 1 · data
  if (stopAt === 1) stopped(1)
  else {
    const q = (run.quality?.overall ?? null)
    const stale = (run.quality?.stale ?? []).map((s) => s.toUpperCase()).includes(d.symbol.toUpperCase())
    if (stale) push(1, 'Prices for this stock were old on this run.', 'warn', 'Old prices')
    else if (q && q.fresh && q.issues.length === 0) push(1, 'Prices were fresh and passed the data check.', 'ok', 'OK')
    else if (q) push(1, `The data check flagged: ${q.issues[0] ?? 'prices not fresh'}.`, 'warn', 'Check')
    else push(1, 'Data quality not recorded: the data check result was not stored, so the prices are not treated as fresh.', 'none', 'Not recorded')
  }

  // 2 · market (stored for the whole run)
  if (stopAt === 2) stopped(2)
  else {
    const mode = run.banner.mode
    if (mode) push(2, MARKET_PLAIN[mode] ?? mode, mode === 'NORMAL' ? 'ok' : 'warn', (MARKET_LABEL[mode] ?? mode).toUpperCase())
    else push(2, 'The market mode was not stored.', 'none', 'Not recorded')
  }

  // 3 · situation
  if (stopAt === 3) stopped(3)
  else {
    const sit = stockSituations(run, d.symbol).find((s) => s.label && s.label !== 'unlabelled')
    if (sit) push(3, sit.evidence[0] ? `${sit.label}: ${sit.evidence[0]}` : sit.label, sit.suggest_defensive ? 'warn' : 'ok', sit.is_unknown ? 'NEW' : 'NAMED')
    else if (after(3)) push(3, NOT_RECORDED, 'none', 'Not recorded')
    else push(3, 'No special situation was named for this stock.', 'ok', 'Nothing unusual')
  }

  // 4 · similar past cases (measured track record, never a promise)
  if (stopAt === 4) stopped(4)
  else {
    const tr = d.honest_score?.track_record
    if (tr?.enough_evidence && tr.n != null && tr.hit_rate != null) {
      const hits = Math.round(tr.hit_rate * tr.n)
      push(4, `${tr.n} similar past cases: ${hits} reached the target, ${tr.n - hits} did not. Past results, not a promise.${d.honest_score?.research_note ? ` ${d.honest_score.research_note}` : ''}`, 'ok', 'MEASURED')
    } else if (d.evidence_text) push(4, d.evidence_text, 'ok', 'NOTED')
    else push(4, after(4) ? NOT_RECORDED : 'Not enough similar past cases to measure.', 'none', 'Not recorded')
  }

  // 5 · opinion (the score is a ranking among today's ideas)
  if (stopAt === 5) stopped(5)
  else {
    const scores = run.decisions.filter((x) => x.kind === 'idea').map((x) => x.confidence)
    const rank = d.kind === 'idea' ? scoreRank(d.confidence, scores) : null
    const pts = scorePoints(d.confidence)
    if (pts != null) push(5, `Score ${pts}${rank ? ` — ${rankText(rank).toLowerCase()}` : ''}. A ranking, not a chance of profit.`, 'ok', rank ? `RANK #${rank.rank}` : 'SCORED')
    else push(5, 'No score was stored for this stock.', 'none', 'Not recorded')
  }

  // 6 · safety check
  if (stopAt === 6) stopped(6)
  else if (!owner) {
    // No account safety step for a customer: the account limits belong to a private test portfolio.
  } else if (word === 'TRADE' && d.reasons.some((r) => LIMITS_OFF.test(r)))
    push(6, 'The account’s safety limits were switched off for testing, so none were applied.', 'warn', 'LIMITS OFF')
  else if (word === 'TRADE') push(6, 'Passed: the account’s safety limits allow it.', 'ok', 'PASSED')
  else push(6, NOT_RECORDED, 'none', 'Not recorded')

  // 7 · decide
  const plainWords = wordPlain(d)
  if (stopAt === 7) push(7, `${stop!.why.text} ${plainWords[word] ?? ''}`.trim(), 'word', word)
  else push(7, plainWords[word] ?? word, 'word', word)

  // 8 · learn
  push(8, 'Happens after an idea finishes. You will see it in History.', 'later', 'LATER')
  return withSavedChecks(steps, d.checks, stopAt)
}

/** Which saved checks (#261, brain/evidence.py) belong to which step (1-6). Step 7 is the decision itself. */
export const CHECKS_OF_STEP: Record<number, readonly string[]> = {
  1: ['data_quality', 'data_freshness'],
  2: ['market_state'],
  3: ['sector', 'setups', 'news_events'],
  4: ['similar_cases'],
  5: ['model_opinion', 'prediction_identity'],
  6: ['risk_gate'],
}

type CheckResult = 'pass' | 'block' | 'unavailable' | 'skipped'

/** One step's result from its saved checks: a block outweighs everything, then a required check that could not
 * run, then all switched off, then a pass. null when the step saved no check. */
export function stepCheckResult(checks: DecisionCheck[] | null | undefined, n: number): CheckResult | null {
  const names = CHECKS_OF_STEP[n]
  const mine = (checks ?? []).filter((c) => names?.includes(c.check))
  if (mine.length === 0) return null
  if (mine.some((c) => c.state === 'BLOCK')) return 'block'
  if (mine.some((c) => c.state === 'UNAVAILABLE' && c.required)) return 'unavailable'
  if (mine.every((c) => c.state === 'SKIPPED')) return 'skipped'
  if (mine.some((c) => c.state === 'PASS')) return 'pass'
  return 'unavailable'
}

/** #386: fill steps the record could not speak for from the checks the decision saved. The stopping step, the
 * decision (7) and learning (8) keep their own lines. A step after the stop stays "not reached" (stepPasses), so
 * a pass there is tagged "passed too", never counted. A saved block is never hidden behind an "ok". */
function withSavedChecks(steps: BrainStep[], checks: DecisionCheck[] | null | undefined, stopAt: number): BrainStep[] {
  if (!checks || checks.length === 0) return steps
  return steps.map((s) => {
    if (s.n >= 7 || s.n === stopAt) return s
    const result = stepCheckResult(checks, s.n)
    if (result === null) return s
    const after = s.n > stopAt
    if (result === 'block') {
      return after
        ? { ...s, line: 'Also checked: this step would have held it back too.', state: 'warn', tag: 'ALSO FLAGGED' }
        : { ...s, line: 'This check raised a concern.', state: 'warn', tag: 'FLAGGED' }
    }
    if (s.state !== 'none') return s // the run already says something true for this step
    if (result === 'unavailable')
      return { ...s, line: 'This check could not run on this day.', state: 'none', tag: "COULDN'T CHECK" }
    if (result === 'skipped') return { ...s, line: 'This check is switched off.', state: 'na', tag: 'NOT USED' }
    return after
      ? { ...s, line: 'Also checked: this step passed. The idea had already stopped earlier.', state: 'none', tag: 'PASSED TOO' }
      : { ...s, line: 'Passed this check.', state: 'ok', tag: 'PASSED' }
  })
}
