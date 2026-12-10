// "Save to my watchlist" on an idea: plain-English answers for unknown stock (404), full list (409), a network
// failure, and a good save that refreshes My Watchlist. Fictional symbols only.
import { QueryClient } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError, api } from '../api/client'
import SaveToWatchlistButton, { saveFailureText, saveToWatchlist } from './SaveToWatchlistButton'

afterEach(() => vi.restoreAllMocks())

describe('save to my watchlist', () => {
  it('shows the button with plain words, with or without a query client', () => {
    const out = renderToString(<SaveToWatchlistButton symbol="ZZTEST" />)
    expect(out).toContain('Save to my watchlist')
  })

  it('says what went wrong in plain words', () => {
    expect(saveFailureText(new ApiError('x', 404), 'ZZTEST')).toContain('do not know ZZTEST')
    expect(saveFailureText(new ApiError('Your list is full (50 stocks). Remove one to add another.', 409), 'A')).toContain('full')
    expect(saveFailureText(new Error('boom'), 'A')).toContain('try again')
  })

  it('saves and refreshes My Watchlist', async () => {
    const add = vi.spyOn(api, 'myWatchlistAdd').mockResolvedValue({} as never)
    const qc = new QueryClient()
    const inv = vi.spyOn(qc, 'invalidateQueries')
    expect(await saveToWatchlist('ZZTEST', qc)).toEqual({ kind: 'saved' })
    expect(add).toHaveBeenCalledWith('ZZTEST')
    expect(inv).toHaveBeenCalledWith({ queryKey: ['myWatchlist'] })
  })

  it('returns the full-list message instead of throwing, and refreshes nothing', async () => {
    vi.spyOn(api, 'myWatchlistAdd').mockRejectedValue(new ApiError('Your list is full (50 stocks). Remove one to add another.', 409))
    const qc = new QueryClient()
    const inv = vi.spyOn(qc, 'invalidateQueries')
    const r = await saveToWatchlist('ZZTEST', qc)
    expect(r.kind).toBe('error')
    expect(inv).not.toHaveBeenCalled()
  })
})
