// Portfolio > Reports draws what the server sent: days done / left and scores always, results only when unsealed.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { IdeaReport, IdeaReportRow } from '../../api/types'
import IdeaReports, { reportLinkSymbol, reportRowKey } from './IdeaReports'
import { ACTIONABLE } from '../recommendationFixtures'

const row = (over: Partial<IdeaReportRow> = {}): IdeaReportRow => ({
  symbol: 'CYIENT', word: 'WATCH', entry_day: '2026-11-06', entry_score: 72, score_band: '70-80', latest_score: 76,
  latest_word: 'WATCH', still_this_word: true, horizon_days: 15, days_done: 4, days_left: 11, regime: 'DEFENSIVE',
  status: 'tracking', sealed: true, outcome: null, return_pct: null, best_pct: null, worst_pct: null, result_days: null,
  ...over,
})

const report = (rows: IdeaReportRow[], sealed: boolean): IdeaReport => ({
  from: '2026-09-12', to: '2026-11-11', sessions: 20, last_session: '2026-11-10', rows,
  summary: {
    ideas: rows.length, tracking: rows.filter((r) => r.status === 'tracking').length, due: 0,
    finished: rows.filter((r) => r.status === 'finished').length, still_this_word: rows.length, sealed_ideas: sealed ? rows.length : 0,
    results: { ideas: sealed ? 0 : 1, target: sealed ? 0 : 1, stop: 0, timeout: 0, avg_return_pct: sealed ? null : 8 },
  },
  seal: { active: sealed, from: '2026-10-14', text: 'Sealed', outcome_filter_hides_sealed: false },
  options: { words: ['TRADE', 'WATCH'], bands: ['90+', '80-90', '70-80', '60-70', 'below 60'], horizons: [15], regimes: ['DEFENSIVE'], outcomes: ['target', 'stop', 'timeout', 'open'] },
})

function draw(data: IdeaReport) {
  const qc = new QueryClient()
  qc.setQueryData(['ideaReport', 'mine', 'WATCH', '', '', '', '', false], data)
  // React puts <!-- --> between text pieces; drop them so assertions read like the page.
  return renderToString(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <IdeaReports />
      </MemoryRouter>
    </QueryClientProvider>,
  ).replace(/<!-- -->/g, '')
}

describe('IdeaReports', () => {
  it('shows days done and left and the score then and now, but no result, while sealed', () => {
    const html = draw(report([row()], true))
    expect(html).toContain('CYIENT')
    expect(html).toContain('11 of 15')
    expect(html).toContain('72')
    expect(html).toContain('76')
    expect(html).toContain('data-testid="report-sealed"')
    expect(html).toContain('Hidden')
    expect(html).not.toContain('+8.0%')
  })

  it('shows an overrule in its own column while the idea stays under its saved word', () => {
    const html = draw(
      report(
        [row({ word: 'TRADE', recommendation: ACTIONABLE, overruled_word: 'WAIT', overruled_at: '2026-11-07T10:30:00+05:30', overrule_reason: 'results due' })],
        true,
      ),
    )
    expect(html).toContain('Your overrule')
    expect(html).toContain('Buy')
    expect(html).toContain('Wait')
    expect(html).toContain('on 7 Nov')
    expect(html).toContain('results due')
  })

  it('says None when there is no overrule', () => {
    const html = draw(report([row()], true))
    expect(html).toContain('data-testid="overrule-cell"')
    expect(html).toContain('None')
  })

  it('shows the result and the +8% / −4% counts once unsealed', () => {
    const html = draw(
      report([row({ sealed: false, status: 'finished', outcome: 'target', return_pct: 8, result_days: 6 })], false),
    )
    expect(html).toContain('+8.0%')
    expect(html).toContain('Hit +8% first')
    expect(html).not.toContain('data-testid="report-sealed"')
  })

  it('lets the owner pick the score ranges', () => {
    const html = draw(report([row()], true))
    for (const b of ['90+', '80-90', '70-80', '60-70']) expect(html).toContain(b)
  })

  it('shows only the stocks we hold or sold by default, with every filter as a dropdown', () => {
    const html = draw(report([row()], true))
    expect(html).toContain('Only stocks we hold or sold')
    expect(html).toContain('Reset filters')
    expect(html).toContain('data-testid="report-filters"')
    expect((html.match(/<select/g) ?? []).length).toBe(4) // score, horizon, market mood, outcome (Decision is a button group)
    expect(html).toContain('aria-pressed="true">Watch') // Decision starts on Watch
  })
})

describe('Reports row identity survives a rename', () => {
  it('one stock under its old and new symbol is the same row key; no id falls back to the symbol', () => {
    const base = { word: 'WATCH', entry_day: '2026-12-01' }
    expect(reportRowKey({ ...base, symbol: 'OLDCO', security_id: 7 })).toBe(reportRowKey({ ...base, symbol: 'NEWCO', security_id: 7 }))
    expect(reportRowKey({ ...base, symbol: 'AAA', security_id: 7 })).not.toBe(reportRowKey({ ...base, symbol: 'AAA', security_id: 8 }))
    expect(reportRowKey({ ...base, symbol: 'AAA', security_id: null })).toBe('AAA-WATCH-2026-12-01')
  })
})

describe('Reports link symbol', () => {
  it("uses today's symbol after a rename, and the stored symbol when none is sent", () => {
    expect(reportLinkSymbol({ symbol: 'OLDCO', current_symbol: 'NEWCO' })).toBe('NEWCO')
    expect(reportLinkSymbol({ symbol: 'OLDCO', current_symbol: null })).toBe('OLDCO')
    expect(reportLinkSymbol({ symbol: 'OLDCO' })).toBe('OLDCO')
  })
})
