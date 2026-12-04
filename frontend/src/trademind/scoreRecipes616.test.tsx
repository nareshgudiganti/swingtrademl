import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import { ScoreRecipesView } from './ScoreRecipes'

describe('ScoreRecipesView', () => {
  const data = {
    symbol: 'TCS',
    rows: [
      { date: '2026-11-19', score: 0.5, source: 'backfill', model: null, recipe_id: null, recipe_text: 'recipe not recorded' },
      {
        date: '2026-11-20', score: 0.61, source: 'v1_scan', model: 'swing_classifier v3', recipe_id: 'abc',
        recipe_text: 'Scored by the classic bot, 310 days of prices, model swing_classifier v3',
      },
    ],
  }

  it('shows the plain-English recipe, newest first, and "recipe not recorded" for old rows', () => {
    const html = renderToStaticMarkup(<ScoreRecipesView data={data} />)
    expect(html).toContain('Scored by the classic bot, 310 days of prices, model swing_classifier v3')
    expect(html).toContain('recipe not recorded')
    expect(html.indexOf('classic bot')).toBeLessThan(html.indexOf('recipe not recorded'))
    expect(html.match(/data-testid="score-recipe-row"/g)).toHaveLength(2)
  })

  it('renders nothing when there are no rows', () => {
    expect(renderToStaticMarkup(<ScoreRecipesView data={{ symbol: 'X', rows: [] }} />)).toBe('')
  })
})
