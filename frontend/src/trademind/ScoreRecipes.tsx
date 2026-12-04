// Owner-only (#616 row 8): how each saved daily score of this stock was made, in plain words. The server refuses
// anyone but the owner, so for everybody else this renders nothing. Old rows say "recipe not recorded".

import { useQuery } from '@tanstack/react-query'

import { api } from '../api/client'
import type { StockScoreRecipes } from '../api/types'
import { Card } from './ui'

const shortDate = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })

export function ScoreRecipesView({ data }: { data: StockScoreRecipes }) {
  if (data.rows.length === 0) return null
  return (
    <Card title="How each score was made" sub="Owner only. Recorded when the score was saved, never guessed afterwards">
      <div className="tm-rows" data-testid="score-recipes">
        {[...data.rows].reverse().map((r) => (
          <div key={`${r.date}-${r.source}-${r.model ?? ''}`} className="tm-row" data-testid="score-recipe-row">
            <span>
              <span className="tm-dim">{shortDate(r.date)} </span>
              <span className="tm-num tm-strong">{Math.round(r.score * 100)}</span>
            </span>
            <span className={r.recipe_id ? '' : 'tm-dim'}>{r.recipe_text}</span>
          </div>
        ))}
      </div>
    </Card>
  )
}

export function ScoreRecipes({ symbol }: { symbol: string }) {
  const q = useQuery({
    queryKey: ['stock-score-recipes', symbol],
    queryFn: () => api.stockScoreRecipes(symbol),
    enabled: !!symbol,
    retry: false,
  })
  if (!q.data) return null // not the owner, not loaded, or no such stock: show nothing
  return <ScoreRecipesView data={q.data} />
}
