// One-tap "Save to my watchlist" for an idea card. Calls the existing add route (it is safe to repeat: a stock that
// is already on the list just comes back as saved). Plain-English answers for the three refusals: unknown stock
// (404), list full at 50 (409), and anything else. Display and save only: nothing here trades.
import { QueryClientContext, type QueryClient } from '@tanstack/react-query'
import { useContext, useState } from 'react'

import { ApiError, api } from '../api/client'

type State = { kind: 'idle' } | { kind: 'busy' } | { kind: 'saved' } | { kind: 'error'; text: string }

/** What to tell the person when the save is refused. Uses the server's own sentence for a full list. */
export function saveFailureText(e: unknown, symbol: string): string {
  if (e instanceof ApiError) {
    if (e.status === 404) return `We do not know ${symbol} as an NSE stock, so it could not be saved.`
    if (e.status === 409) return e.message || 'Your list is full (50 stocks). Remove one to save another.'
    if (e.status === 401 || e.status === 403) return 'Sign in to save stocks to your watchlist.'
  }
  return 'Could not save this stock just now. Please try again.'
}

/** Save the stock, then refresh every My Watchlist query. Never throws: a refusal comes back as plain words. */
export async function saveToWatchlist(symbol: string, client?: QueryClient): Promise<State> {
  try {
    await api.myWatchlistAdd(symbol)
  } catch (e) {
    return { kind: 'error', text: saveFailureText(e, symbol) }
  }
  if (client) {
    void client.invalidateQueries({ queryKey: ['myWatchlist'] })
    void client.invalidateQueries({ queryKey: ['myWatchlistTracker'] })
    void client.invalidateQueries({ queryKey: ['myWatchlistOutcomes'] })
  }
  return { kind: 'saved' }
}

export default function SaveToWatchlistButton({ symbol }: { symbol: string }) {
  const client = useContext(QueryClientContext)
  const [state, setState] = useState<State>({ kind: 'idle' })

  const save = async () => {
    setState({ kind: 'busy' })
    setState(await saveToWatchlist(symbol, client))
  }

  return (
    <div className="tm-save-watch" data-testid="save-to-watchlist" data-state={state.kind}>
      {state.kind === 'saved' ? (
        <span className="tm-dim" role="status">{`${symbol} is on your watchlist.`}</span>
      ) : (
        <button type="button" className="tm-btn" disabled={state.kind === 'busy'} onClick={() => void save()}>
          {state.kind === 'busy' ? 'Saving…' : 'Save to my watchlist'}
        </button>
      )}
      {state.kind === 'error' && <p className="tm-dim" role="alert" style={{ margin: '0.3rem 0 0' }}>{state.text}</p>}
    </div>
  )
}
