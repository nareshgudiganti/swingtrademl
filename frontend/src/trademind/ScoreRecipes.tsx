// Owner-only (#616 row 8): how each saved daily score of this stock was made, in plain words. The server refuses
// anyone but the owner, so for everybody else this renders nothing. Old rows say "recipe not recorded".


import { api } from '../api/client'
import { NotInPlan, useRouteAccess, useRouteQuery } from '../lib/capabilities'
import type { StockScoreRecipes } from '../api/types'
import { Card } from './ui'

const shortDate = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })

export function ScoreRecipesView({ data }: { data: StockScoreRecipes }) {
  const groups = data.groups.filter((g) => g.rows.length > 0)
  if (groups.length === 0) return null
  return (
    <Card title="How each score was made" sub="Owner only. Recorded when the score was saved, never guessed afterwards">
      {groups.map((g) => (
        <div key={g.horizon_days ?? 'none'} data-testid="score-recipes-group" data-horizon={g.horizon_days ?? 'none'}>
          <div className="tm-dim tm-strong">{g.label}</div>
          <div className="tm-rows" data-testid="score-recipes">
            {[...g.rows].reverse().map((r) => (
              <div key={`${r.id}`} className="tm-row" data-testid="score-recipe-row">
                <span>
                  <span className="tm-dim">{shortDate(r.date)} </span>
                  <span className="tm-num tm-strong">{Math.round(r.score * 100)}</span>
                </span>
                <span className={r.recipe_id ? '' : 'tm-dim'}>{r.recipe_text}</span>
              </div>
            ))}
          </div>
        </div>
      ))}
    </Card>
  )
}

export function ScoreRecipes({ symbol }: { symbol: string }) {
  const q = useRouteQuery('score_recipes', {
    queryKey: ['stock-score-recipes', symbol],
    queryFn: () => api.stockScoreRecipes(symbol),
    enabled: !!symbol,
    retry: false,
  })
  const { allowed } = useRouteAccess('score_recipes')
  if (!allowed) return <NotInPlan what="How the score was built" />
  if (!q.data) return null // not the owner, not loaded, or no such stock: show nothing
  return <ScoreRecipesView data={q.data} />
}
