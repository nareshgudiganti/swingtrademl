// Features 6 + 7 (Records): the query rules, the Indian financial year choices, and the card's controls.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import { PaperReportCard, rupees } from './PaperReportCard'
import {
  NOT_RECORDED_NOTE, calendarQuarterChoices, calendarQuarterLabel, calendarQuarterOf, customRangeProblem, fyChoices, fyLabel, fyStartOf, reportParams,
} from './paperReport'

describe('the Indian financial year', () => {
  it('starts on 1 April', () => {
    expect(fyStartOf(new Date(2026, 2, 31))).toBe(2025) // 31 March 2026 is still FY 2025-26
    expect(fyStartOf(new Date(2026, 3, 1))).toBe(2026) // 1 April 2026 begins FY 2026-27
    expect(fyStartOf(new Date(2025, 11, 31))).toBe(2025)
    expect(fyLabel(2025)).toBe('FY 2025-26')
    expect(fyLabel(2099)).toBe('FY 2099-00')
  })
  it('offers the latest years first, from the one that holds today', () => {
    expect(fyChoices(new Date(2026, 11, 10), 3)).toEqual([2026, 2025, 2024])
    expect(fyChoices(new Date(2026, 1, 10), 2)).toEqual([2025, 2024])
  })
})

describe('the calendar quarter', () => {
  it('is January-March, April-June, July-September, October-December of one year', () => {
    expect(calendarQuarterOf(new Date(2026, 0, 1))).toBe('2026-Q1')
    expect(calendarQuarterOf(new Date(2026, 2, 31))).toBe('2026-Q1') // still Q1 of the calendar year, though Q4 of FY 2025-26
    expect(calendarQuarterOf(new Date(2026, 3, 1))).toBe('2026-Q2')
    expect(calendarQuarterOf(new Date(2026, 11, 31))).toBe('2026-Q4')
    expect(calendarQuarterLabel('2026-Q1')).toBe('Q1 2026 (Jan-Mar)')
  })
  it('offers the latest quarters first, across a year end', () => {
    expect(calendarQuarterChoices(new Date(2026, 1, 10), 3)).toEqual(['2026-Q1', '2025-Q4', '2025-Q3'])
  })
  it('is sent to the server instead of dates, for the table and the file alike', () => {
    expect(reportParams({ period: 'cquarter', calendarQuarter: '2026-Q1', since: '2026-01-01', until: '2026-02-01', horizon: 10 })).toEqual({
      book: 'bot', calendar_quarter: '2026-Q1', horizon: 10,
    })
  })
})

describe('the query the table and the file share', () => {
  it('always asks for the bot book, and a financial year replaces dates', () => {
    expect(reportParams({ period: 'month' })).toEqual({ book: 'bot' })
    expect(reportParams({ period: 'fy', fy: 2025, since: '2025-01-01', until: '2025-02-01' })).toEqual({ book: 'bot', fy: 2025 })
    expect(reportParams({ period: 'custom', since: '2026-01-01', until: '2026-01-31', securityId: 7, horizon: 5 })).toEqual({
      book: 'bot', since: '2026-01-01', until: '2026-01-31', security_id: 7, horizon: 5,
    })
  })
  it('refuses a custom range that is missing or backwards', () => {
    expect(customRangeProblem('', '2026-01-31')).toBe('Pick both dates.')
    expect(customRangeProblem('2026-02-01', '2026-01-31')).toBe('The end date is before the start date.')
    expect(customRangeProblem('2026-01-31', '2026-01-31')).toBeNull()
  })
})

describe('the card', () => {
  const draw = () =>
    renderToString(
      <QueryClientProvider client={new QueryClient()}>
        <PaperReportCard />
      </QueryClientProvider>,
    ).replace(/<!-- -->/g, '')
  it('shows the period choices, the date choices, the filters and the download', () => {
    const out = draw()
    for (const word of ['By day', 'By month', 'By quarter', 'By calendar quarter', 'By financial year', 'All my trades', 'One financial year', 'One calendar quarter', 'My own dates', 'All stocks', 'Plan length', 'Download as a spreadsheet']) {
      expect(out).toContain(word)
    }
    expect(out).toContain('data-testid="paper-report-download"')
  })
  it('prints rupees with Indian grouping and a real minus sign', () => {
    expect(rupees('1234567.50')).toBe('₹12,34,567.50')
    expect(rupees('-0.05')).toBe('−₹0.05')
    expect(rupees('0.00')).toBe('₹0.00')
  })
  it('says plainly that a finished trade stores no rule version', () => {
    expect(NOT_RECORDED_NOTE).toContain('not recorded')
  })
})
