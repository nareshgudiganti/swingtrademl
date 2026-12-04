// #616 row 3: the Dashboard's action word comes from the server's levels (GET /ml/thresholds).
// With no levels (loading or failed) it shows the score and no word.
import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { MlThresholds } from '../api/types'
import { ActionCell, actionFor, levelsFrom } from './Dashboard'

const t: MlThresholds = {
  buy_bar: 0.6, downtrend_boost: 0.1, downtrend_buy_bar: 0.7, exit_confidence: 0.3, watch_gap: 0.1, strong_gap: 0.1,
}

describe('Dashboard action word from the server levels', () => {
  it('shows the word using the server buy bar, boost and exit level', () => {
    const calm = levelsFrom(t, false)
    expect(actionFor(0.65, false, calm)?.label).toBe('BUY')
    expect(actionFor(0.72, false, calm)?.label).toBe('STRONG BUY')
    expect(actionFor(0.52, false, calm)?.label).toBe('WATCH')
    expect(actionFor(0.2, false, calm)?.label).toBe('AVOID')
    // the server's exit level (0.30), not the old hard-coded 0.35
    expect(actionFor(0.32, true, calm)?.label).toBe('HOLD')
    expect(actionFor(0.3, true, calm)?.label).toBe('SELL / EXIT')
    // downtrend: the server's boost raises the bar
    expect(actionFor(0.65, false, levelsFrom(t, true))?.label).toBe('WATCH')
    expect(renderToString(<ActionCell action={actionFor(0.65, false, calm)} />)).toContain('BUY')
  })

  it('shows no action word when the levels are unavailable', () => {
    const none = levelsFrom(undefined, false)
    expect(none).toBeNull()
    expect(actionFor(0.9, false, none)).toBeNull()
    const html = renderToString(<ActionCell action={actionFor(0.9, true, none)} />)
    expect(html).not.toMatch(/BUY|SELL|HOLD|WATCH|AVOID/)
  })
})
