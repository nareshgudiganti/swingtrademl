import { describe, expect, it } from 'vitest'

import {
  SCORE_HINT,
  scoreMove,
  actionLabelText,
  decisionScore,
  rankText,
  scoreBandText,
  scoreLabel,
  scoreLabelLong,
  scorePoints,
  scoreRank,
  signalScore,
  withoutScorePercent,
} from './scoreText'

const day = [0.44, 0.71, 0.58, null]

describe('scorePoints', () => {
  it('turns 0-1 into a whole number out of 100', () => {
    expect(scorePoints(0.716)).toBe(72)
    expect(scorePoints(0)).toBe(0)
    expect(scorePoints(1.2)).toBe(100)
  })
  it('is null when there is no score', () => {
    expect(scorePoints(null)).toBeNull()
    expect(scorePoints(undefined)).toBeNull()
    expect(scorePoints(Number.NaN)).toBeNull()
  })
})

describe('scoreRank', () => {
  it('ranks highest first among the day scores, skipping missing ones', () => {
    expect(scoreRank(0.71, day)).toEqual({ rank: 1, of: 3 })
    expect(scoreRank(0.58, day)).toEqual({ rank: 2, of: 3 })
    expect(scoreRank(0.44, day)).toEqual({ rank: 3, of: 3 })
  })
  it('gives equal scores the same place', () => {
    expect(scoreRank(0.5, [0.6, 0.5, 0.5, 0.4])).toEqual({ rank: 2, of: 4 })
    expect(scoreRank(0.4, [0.6, 0.5, 0.5, 0.4])).toEqual({ rank: 4, of: 4 })
  })
  it('is null when the score is not one of the day scores, or missing', () => {
    expect(scoreRank(0.9, day)).toBeNull()
    expect(scoreRank(null, day)).toBeNull()
    expect(scoreRank(0.5, [])).toBeNull()
  })
})

describe('labels', () => {
  it('shows a rank when the day is known', () => {
    expect(rankText({ rank: 3, of: 12 })).toBe('Rank 3 of 12 today')
    expect(scoreLabel(0.58, day)).toBe('Rank 2 of 3 today')
    expect(scoreLabelLong(0.58, day)).toBe('Rank 2 of 3 today by model score')
  })
  it('falls back to a plain number that says it is not a chance', () => {
    expect(scoreLabel(0.72)).toBe('Model score 72')
    expect(scoreLabel(0.9, day)).toBe('Model score 90')
    expect(scoreLabelLong(0.72)).toBe('Model score 72 (a ranking number, not a chance of profit)')
    expect(scoreLabel(null)).toBe('—')
    expect(scoreLabelLong(null)).toBe('No model score')
  })
  it('never uses a % sign or calls the score a probability', () => {
    const texts = [
      scoreLabel(0.72),
      scoreLabel(0.72, [0.72, 0.5]),
      scoreLabelLong(0.72),
      scoreLabelLong(0.72, [0.72, 0.5]),
      ...['0%-30%', '70%-80%', '80%-100%', '60-70%', '80%+'].map(scoreBandText),
    ]
    for (const t of texts) {
      expect(t).not.toMatch(/%/)
      expect(t).not.toMatch(/probab|likel|odds|\bchance of (?!profit)/i)
    }
    expect(SCORE_HINT).toBe("A ranking among today's ideas, not a chance of making money.")
  })
})

describe('scoreBandText', () => {
  it('drops the % sign from API band names', () => {
    expect(scoreBandText('70%-80%')).toBe('70-80')
    expect(scoreBandText('60-70%')).toBe('60-70')
    expect(scoreBandText('80%+')).toBe('80+')
    expect(scoreBandText('60-70')).toBe('60-70')
  })
})

describe('withoutScorePercent', () => {
  it('takes the % off raw model scores in stored brain lines', () => {
    expect(withoutScorePercent('The active model (ml_main) scores this stock 72%; its buy level is 60%.')).toBe(
      'The active model (ml_main) scores this stock 72; its buy level is 60.',
    )
    expect(withoutScorePercent('Model score 41% is below the buy level 55%.')).toBe('Model score 41 is below the buy level 55.')
    expect(withoutScorePercent('A stronger idea is waiting (INFY, scored 81%) and slots are full.')).toBe(
      'A stronger idea is waiting (INFY, scored 81) and slots are full.',
    )
    expect(withoutScorePercent('Raise the buy level to 70%')).toBe('Raise the buy level to 70')
    expect(withoutScorePercent('Of 120 ideas the model scored 70% to 80% on unseen days')).toBe(
      'Of 120 ideas the model scored 70 to 80 on unseen days',
    )
  })

  it('leaves price moves, hit rates and calibrated chances alone', () => {
    for (const s of ['Up 3.2% today', '+8% before -4%', 'Calibrated chance of +8% before -4%: 31%.', 'won 40% of the time']) {
      expect(withoutScorePercent(s)).toBe(s)
    }
  })
})

describe('actionLabelText', () => {
  it('shows a holding read with the score as a plain number', () => {
    expect(actionLabelText('Still bullish (72% today) — model would buy this fresh right now')).toBe(
      'Still bullish (model score 72 today) — model would buy this fresh right now',
    )
    expect(actionLabelText('Confidence easing (80% → 70%) today — below the buy bar but not weak yet')).toBe(
      'Model score easing (80 → 70) today — below the buy bar but not weak yet',
    )
    expect(actionLabelText('Losing conviction (?% today) — alert already sent')).toBe(
      'Losing conviction (model score ? today) — alert already sent',
    )
    expect(actionLabelText('Up 3.2% — the plan is to sell half at +5%')).toBe('Up 3.2% — the plan is to sell half at +5%')
  })
})

// #325 M2 (P2): Python text (`f"{p:.0%}"`, `round(p*100)`) rounds an exact .5 tie to even. scorePoints does the same on
// the same double (p * 100), so the screen and the server text show one number. Expected values below were
// generated by running Python: [(x, round(x*100)) for x in ...].
describe('scorePoints matches Python round(x*100) (half to even)', () => {
  const PYTHON: [number, number][] = [
    [0.845, 84], [0.835, 84], [0.125, 12], [0.5, 50], [0.995, 100], [0.0, 0], [1.0, 100],
    [0.005, 0], [0.015, 2], [0.025, 2], [0.575, 57], [0.8449, 84], [0.8451, 85], [0.72, 72],
    [0.6, 60], [0.285, 28], [0.295, 30], [0.455, 46], [0.4999999, 50],
  ]
  it.each(PYTHON)('%s is %s', (x, want) => {
    expect(scorePoints(x)).toBe(want)
  })
  it('0.845 is 84 on screen, as the server text says', () => {
    expect(scorePoints(0.845)).toBe(84)
  })
  it('has no score for null, undefined, NaN and infinity', () => {
    expect(scorePoints(null)).toBeNull()
    expect(scorePoints(undefined)).toBeNull()
    expect(scorePoints(NaN)).toBeNull()
    expect(scorePoints(Infinity)).toBeNull()
  })
  it('clamps to 0-100', () => {
    expect(scorePoints(-0.2)).toBe(0)
    expect(scorePoints(1.4)).toBe(100)
  })
  it('scoreMove is the difference of the two shown numbers', () => {
    expect(scoreMove(0.835, 0.845)).toBe(0)
    expect(scoreMove(0.8, 0.845)).toBe(4)
    expect(scoreMove(null, 0.8)).toBeNull()
  })
})

describe('decisionScore (#325 M3)', () => {
  it('is the confidence only when the source says it is a model score', () => {
    expect(decisionScore({ confidence: 0.7, score_source: 'model' })).toBe(0.7)
    expect(decisionScore({ confidence: 0.7, score_source: 'combined' })).toBe(0.7)
  })
  it('is no score when the source is empty: it is another opinion, not a score', () => {
    expect(decisionScore({ confidence: 0.4, score_source: null })).toBeNull()
    expect(decisionScore({ confidence: 0.4, score_source: 'other' })).toBeNull()
  })
  it('keeps an older backend (no score_source sent) as before', () => {
    expect(decisionScore({ confidence: 0.4 })).toBe(0.4)
  })
})

describe('signalScore (#325 M1b)', () => {
  it('prefers the model score over the stored confidence', () => {
    expect(signalScore({ confidence: 0.7, features: { probability: 0.3 } })).toBe(0.3)
    expect(signalScore({ confidence: 0.7, model_score: 0.3 })).toBe(0.3)
    expect(signalScore({ confidence: 0.55, features: null })).toBe(0.55)
  })
})
