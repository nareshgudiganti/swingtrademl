// V2-M06-T04 (TM-074): totals, profit and scores come from the server; a screen shows them, it does not work them out.
//
// This reads the source of the TradeMind screens and counts the places that add up money or turn a raw score into a
// number themselves. Every place known today is listed with its finding in docs/ai/v2-tracker/audits/V2-M06-T04.md.
// A new one fails here, naming the file. A fixed one also fails: lower or remove its count.
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const dir = path.dirname(fileURLToPath(import.meta.url))

/** Adding up a money field over rows: `.reduce(... x.net_pnl ...)` or `total += x.net_pnl`. */
const MONEY = '(?:\\w*pnl|invested|current_value|charges|cost_basis|total_value)'
const SUM = new RegExp(`\\.reduce\\(.*\\.${MONEY}\\b|\\+=\\s*\\(?\\w+\\.${MONEY}\\b`)
/** A 0-1 score turned into points without `scorePoints`, the one rule that rounds like the server. */
const SCORE = /Math\.round\([^;]*\b(?:score|confidence)\b[^;]*\*\s*100/

const KNOWN_SUMS: Record<string, { lines: number; finding: string }> = {
  'pages/PaperPositions.tsx': { lines: 10, finding: 'F2, F5; the open book has no invested or day total from the server' },
  'pages/MyHoldings.tsx': { lines: 2, finding: 'F6: the server sends no total for these rows' },
  'pages/Records.tsx': { lines: 5, finding: 'F5: totals of a list the server cuts at 1,000 trades' },
  'trackerRules.ts': { lines: 2, finding: 'F6: the Groww strip; the server sends no total' },
}
const KNOWN_SCORES: Record<string, { lines: number; finding: string }> = {
  'SavedIdeaOutcomes.tsx': { lines: 1, finding: 'F7' },
  'ScoreRecipes.tsx': { lines: 1, finding: 'F7' },
  'StockDataChecks.tsx': { lines: 1, finding: 'data quality, not a stock score' },
  'watchlistRules.ts': { lines: 1, finding: 'F7' },
}

function files(d: string): string[] {
  return fs.readdirSync(d, { withFileTypes: true }).flatMap((e) => {
    const p = path.join(d, e.name)
    if (e.isDirectory()) return files(p)
    return /\.tsx?$/.test(e.name) && !/\.test\.tsx?$|[fF]ixtures?\./.test(e.name) ? [p] : []
  })
}

function count(rule: RegExp): Record<string, number> {
  const out: Record<string, number> = {}
  for (const f of files(dir)) {
    const n = fs.readFileSync(f, 'utf8').split('\n').filter((l) => !/^\s*(\/\/|\*|\/\*)/.test(l) && rule.test(l)).length
    if (n > 0) out[path.relative(dir, f).replaceAll('\\', '/')] = n
  }
  return out
}

const lines = (known: Record<string, { lines: number }>) => Object.fromEntries(Object.entries(known).map(([f, k]) => [f, k.lines]))

describe('the screens show the server’s figures', () => {
  it('no new place adds up money in the browser', () => {
    expect(count(SUM)).toEqual(lines(KNOWN_SUMS))
  })
  it('no new place rounds a raw score its own way', () => {
    expect(count(SCORE)).toEqual(lines(KNOWN_SCORES))
  })
  it('the rules catch what they are for', () => {
    expect(SUM.test('const net = rows.reduce((s, t) => s + t.net_pnl, 0)')).toBe(true)
    expect(SUM.test('cur.pnl += p.unrealized_pnl ?? 0')).toBe(true)
    expect(SUM.test('const n = rows.reduce((s) => s + 1, 0)')).toBe(false)
    expect(SCORE.test('Math.round(e.brain.score * 100)')).toBe(true)
    expect(SCORE.test('scorePoints(d.confidence)')).toBe(false)
  })
})
