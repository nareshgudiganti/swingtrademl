import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { DetailedPosition } from '../api/types'
import { ScoreToday, isNewModel, scoreChange, scoreNow } from './HeldRead'

// Fictional positions; only the served score fields matter.
const p = (over: Partial<DetailedPosition>) => ({ symbol: 'AAA', ...over }) as DetailedPosition
const html = (x: DetailedPosition) => renderToStaticMarkup(<ScoreToday p={x} />)

describe('score change by the served state', () => {
  it('ok: shows the change arrow', () => {
    const x = p({ score_now: 0.7, score_change: -4, score_change_state: 'ok' })
    expect(scoreChange(x)).toBe(-4)
    expect(html(x)).toContain('▼')
  })
  it('new_model: no change, a "new model" label', () => {
    const x = p({ score_now: 0.7, score_change: null, score_change_state: 'new_model' })
    expect(scoreChange(x)).toBeNull()
    expect(isNewModel(x)).toBe(true)
    expect(html(x)).toContain('new model')
    expect(html(x)).not.toContain('▼')
  })
  it('no_previous: the score with no change and no label', () => {
    const x = p({ score_now: 0.7, score_change: 5, score_change_state: 'no_previous' })
    expect(scoreChange(x)).toBeNull()
    expect(html(x)).not.toMatch(/▲|▼|new model/)
  })
  it('no_score: "Score not available", never 0', () => {
    const x = p({ score_now: null, score_change_state: 'no_score' })
    expect(scoreNow(x)).toBeNull()
    expect(html(x)).toContain('Score not available')
  })
})
