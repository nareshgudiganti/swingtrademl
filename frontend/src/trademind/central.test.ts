// C5-C7 (CENTRALIZATION audit): the server is the single source for these numbers and the screens only format them.
// A literal or a local recount that comes back fails here, naming the file and the text.
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const here = path.dirname(fileURLToPath(import.meta.url))
const read = (rel: string) => fs.readFileSync(path.join(here, rel), 'utf8')

describe('C5: the paper total return is the server figure', () => {
  it('PaperPositions does not divide by a cost built from the capped trade list', () => {
    const text = read('pages/PaperPositions.tsx')
    expect(text).not.toMatch(/totalCost/)
    expect(text).not.toMatch(/t\.quantity \* t\.entry_price/)
    expect(text).toContain('total_pnl_pct')
  })
})

describe('C6: the trial day is the count the server serves', () => {
  it('no screen recounts weekdays and holidays', () => {
    const text = read('wave3Rules.ts')
    expect(text).not.toMatch(/trialSessionsSoFar/)
    expect(text).not.toContain('guard < 400')
    expect(text).toContain('trial().sessionsSoFar')
  })
})

describe('C7: plan numbers are read from the server on Records and Learn', () => {
  it('Records has no literal 5% threshold', () => {
    const text = read('pages/Records.tsx')
    expect(text).not.toMatch(/>=\s*0\.05\b/)
    expect(text).not.toMatch(/up by 5% or more/)
    expect(text).toContain('plan().halfPct')
  })

  it('Learn has no literal 4% risk note', () => {
    const text = read('pages/Learn.tsx')
    expect(text).not.toMatch(/the 4% risked/)
    expect(text).toContain('plan().stopPct')
  })
})
