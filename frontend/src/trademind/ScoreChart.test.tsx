import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { IntelBrainAssessment, IntelScore } from '../api/stockIntelligence'
import { ScoreChart, buildChartData, readout, segments } from './ScoreChart'

const m = (version: string) => ({ id: 1, name: 'swing', version })
// newest first, as the read sends them. Fictional FICTO390: 90 -> 50 -> 80
const sc = (date: string, score: number | null, id: number, version = 'v1') =>
  ({ source: 'score_ledger', session_date: date, score, provenance: { table: 'score_ledger', id }, model: m(version) }) as unknown as IntelScore
const br = (date: string, score: number, id: number) =>
  ({ source: 'brain_horizon_decision', session_date: date, score, provenance: { table: 'b', id }, model: m('b1') }) as unknown as IntelBrainAssessment

const clean = (s: string) => s.replace(/<!-- -->/g, '')
const model = [sc('2026-12-04', 0.8, 13, 'v2'), sc('2026-12-03', 0.5, 12), sc('2026-12-01', 0.9, 11)]

describe('score chart', () => {
  it('draws a model line and a Brain line with a legend naming both and the record ids', () => {
    const brain = [br('2026-12-04', 0.7, 31), br('2026-12-03', 0.6, 30)]
    const html = clean(renderToString(<ScoreChart horizonLabel="5D" scores={model} brain={brain} brainShown />))
    expect(html).toContain('sc-line sc-model')
    expect(html).toContain('sc-line sc-brain')
    const legend = html.match(/data-testid="score-legend".*?<\/ul>/)![0]
    expect(legend).toContain('Model score')
    expect(legend).toContain('Brain score')
    expect(legend).toContain('#11, #12, #13')
    expect(legend).toContain('#30, #31')
  })

  it('a missing day is a gap, never a zero', () => {
    const d = buildChartData([...model].reverse(), undefined)
    // 12-01, 12-03, 12-04 are the only days; add a hole by giving brain a day the model lacks
    const withHole = buildChartData([...model].reverse(), [br('2026-12-02', 0.4, 1)])
    expect(withHole.days.map((x) => x.date)).toContain('2026-12-02')
    expect(withHole.days.find((x) => x.date === '2026-12-02')!.model).toBeNull()
    expect(segments(withHole.days, 'model').length).toBe(2) // broken at 12-02
    expect(d.days.every((x) => x.model !== 0)).toBe(true)
    const html = renderToString(<ScoreChart horizonLabel="5D" scores={[sc('2026-12-04', null, 3), ...model]} brain={[]} brainShown />)
    expect(html).not.toContain('NaN')
  })

  it('marks where the model version changes', () => {
    const html = clean(renderToString(<ScoreChart horizonLabel="5D" scores={model} brain={[]} brainShown />))
    expect(html.match(/score-version-boundary/g)!.length).toBe(1)
    expect(html).toContain('swing v2')
  })

  it('no boundary when the model never changes', () => {
    const same = [sc('2026-12-03', 0.5, 2), sc('2026-12-02', 0.9, 1)]
    expect(renderToString(<ScoreChart horizonLabel="5D" scores={same} brain={[]} brainShown />)).not.toContain('score-version-boundary')
  })

  it('says Brain score not recorded, and draws no Brain line, when there is no Brain series', () => {
    const html = clean(renderToString(<ScoreChart horizonLabel="5D" scores={model} brain={undefined} brainShown />))
    expect(html).toContain('Brain score not recorded')
    expect(html).not.toContain('sc-line sc-brain')
    expect(html).toContain('sc-line sc-model')
  })

  it('members, who do not get the Brain series, see no Brain note or line', () => {
    const html = renderToString(<ScoreChart horizonLabel="5D" scores={model} brain={undefined} brainShown={false} />)
    expect(html).not.toContain('Brain score')
  })

  it('the day readout gives date and score out of 100 with the ranking-number reminder', () => {
    const [last] = buildChartData([...model].reverse(), [br('2026-12-04', 0.7, 31)]).days.slice(-1)
    const t = readout(last!, true)
    expect(t).toContain('4 Dec')
    expect(t).toContain('model score 80 out of 100')
    expect(t).toContain('Brain score 70 out of 100')
    expect(t).toContain('A ranking number, not a chance of profit.')
  })

  it('has no fixed width wider than the viewBox (fits 390 px, no sideways scroll)', () => {
    const html = renderToString(<ScoreChart horizonLabel="5D" scores={model} brain={[]} brainShown />)
    expect(html).toContain('viewBox="0 0 320 120"')
    expect(html).not.toMatch(/<svg[^>]* width="/)
  })
})

describe('missing trading days are gaps (#856 Major)', () => {
  it('a weekday with no row between two saved days is a null day and breaks the line', () => {
    // Mon 7 Dec and Wed 9 Dec saved; Tue 8 Dec has no row.
    const d = buildChartData([sc('2026-12-07', 0.9, 1), sc('2026-12-09', 0.8, 2)], undefined, [])
    expect(d.days.map((x) => x.date)).toEqual(['2026-12-07', '2026-12-08', '2026-12-09'])
    expect(d.days[1]!.model).toBeNull()
    expect(segments(d.days, 'model').length).toBe(2)
    const html = renderToString(<ScoreChart horizonLabel="5D" scores={[sc('2026-12-09', 0.8, 2), sc('2026-12-07', 0.9, 1)]} brain={[]} brainShown />)
    expect(html).not.toContain('sc-line sc-model') // two single days: dots, no joined line
    expect(html.match(/sc-dot sc-model/g)!.length).toBe(2)
  })
  it('weekends and listed holidays are not days', () => {
    const d = buildChartData([sc('2026-12-04', 0.9, 1), sc('2026-12-10', 0.8, 2)], undefined, ['2026-12-09'])
    // Fri 4, (Sat/Sun skipped), Mon 7, Tue 8, (Wed 9 holiday skipped), Thu 10
    expect(d.days.map((x) => x.date)).toEqual(['2026-12-04', '2026-12-07', '2026-12-08', '2026-12-10'])
  })
})
