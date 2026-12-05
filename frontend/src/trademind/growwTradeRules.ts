// #687 plain-English words for Trade Activity and the report import. No numbers are worked out here: the
// server decides every state; this file only names them.

import { researchLabel } from './growwResearch'
import { fmtDayMonth, fmtIstStamp } from './trackerRules'
import type { GrowwTrade, ImportResult, ImportRowState, TradeLinkState } from './growwTradeTypes'

export const LINK_LABEL: Record<TradeLinkState, string> = {
  linked: "Followed the app's advice",
  unlinked: 'Your own pick',
  unresolved: "Can't tell",
}

export const SOURCE_LABEL: Record<GrowwTrade['source'], string> = {
  api: 'Groww, live',
  import: 'Groww report',
}

export const ROW_STATE_LABEL: Record<ImportRowState, string> = {
  new: 'New: will be added',
  already_present: 'Already here: skipped',
  unresolved: 'Not sure: skipped',
  invalid: 'Could not read: skipped',
}

/** When the trade happened, in IST; a report with only a date says so instead of inventing a clock time. */
export function tradeWhen(t: Pick<GrowwTrade, 'traded_at' | 'trade_date'>): string {
  const stamp = fmtIstStamp(t.traded_at)
  if (stamp) return stamp
  const day = fmtDayMonth(t.trade_date)
  return day ? `${day} (time not in the report)` : '—'
}

/** The link cell: the label, and the reason when the app could not tie the buy to its advice. */
export function linkText(link: GrowwTrade['link']): { label: string; reason: string | null } {
  if (!link) return { label: '—', reason: null }
  return { label: researchLabel(link) ?? LINK_LABEL[link.state], reason: link.state === 'linked' ? null : link.text }
}

/** One plain sentence for the preview or the apply result. */
export function importSummary(r: Pick<ImportResult, 'counts' | 'total'>, applied: boolean): string {
  const c = r.counts
  const parts = [
    `${c.new} ${applied ? 'added' : 'to add'}`,
    `${c.already_present} already here`,
    `${c.unresolved} not sure`,
    `${c.invalid} could not be read`,
  ]
  return `${r.total} rows in the file: ${parts.join(', ')}.`
}

export function buyDateText(b: ImportResult['buy_dates'][number], applied: boolean): string {
  if (b.state === 'set') {
    const day = fmtDayMonth(b.date)
    return `${b.symbol}: ${applied ? 'buy date set to' : 'buy date will be set to'} ${day ?? b.date}. The time exit counts from then.`
  }
  if (b.state === 'incomplete') {
    return `${b.symbol}: the report does not add up to the shares you hold, so the buy date stays unknown and the time exit stays paused.`
  }
  return `${b.symbol}: buy date already known, left as it is.`
}
