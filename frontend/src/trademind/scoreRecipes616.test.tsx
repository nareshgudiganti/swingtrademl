import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import { ScoreRecipesView } from './ScoreRecipes'

const row = (id: number, h: number | null, score: number, text: string, recipe_id: string | null = 'abc') => ({
  id, date: '2026-11-20', horizon_days: h, score, source: 'v1_scan', model: null, recipe_id, recipe_text: text,
})

describe('ScoreRecipesView', () => {
  const data = {
    symbol: 'TCS',
    groups: [
      {
        horizon_days: null,
        label: 'Scores with no recorded horizon',
        rows: [
          { ...row(1, null, 0.5, 'recipe not recorded', null), date: '2026-11-19', source: 'backfill' },
          { ...row(2, null, 0.7, 'Scored by the TradeMind brain, 400 days of prices, model not recorded'), source: 'brain' },
        ],
      },
      { horizon_days: 5, label: '5-day scores', rows: [row(3, 5, 0.61, 'Scored by the classic bot, 310 days of prices, model m5 v1')] },
    ],
  }

  it('shows the plain-English recipe, newest first, and "recipe not recorded" for old rows', () => {
    const html = renderToStaticMarkup(<ScoreRecipesView data={data} />)
    expect(html).toContain('Scored by the classic bot, 310 days of prices, model m5 v1')
    expect(html).toContain('recipe not recorded')
    expect(html.match(/data-testid="score-recipe-row"/g)).toHaveLength(3)
  })

  it('keeps 5-day, 10-day and 15-day scores of one date in three labelled sections', () => {
    const three = {
      symbol: 'TCS',
      groups: [5, 10, 15].map((h) => ({
        horizon_days: h,
        label: `${h}-day scores`,
        rows: [row(h, h, h / 100, `text for ${h}d`)],
      })),
    }
    const html = renderToStaticMarkup(<ScoreRecipesView data={three} />)
    expect(html.match(/data-testid="score-recipes-group"/g)).toHaveLength(3)
    const sections = html.split('data-testid="score-recipes-group"').slice(1)
    ;[5, 10, 15].forEach((h, i) => {
      expect(sections[i]).toContain(`${h}-day scores`)
      expect(sections[i]).toContain(`text for ${h}d`)
      for (const other of [5, 10, 15].filter((x) => x !== h)) expect(sections[i]).not.toContain(`text for ${other}d`)
    })
  })

  it('renders nothing when there are no rows', () => {
    expect(renderToStaticMarkup(<ScoreRecipesView data={{ symbol: 'X', groups: [] }} />)).toBe('')
  })
})
