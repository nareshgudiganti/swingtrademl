import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { ClosedBlock, DetailedPosition } from '../../api/types'
import paperSource from './PaperPositions.tsx?raw'
import { AllocationCard, ClosedScoreboard } from './PortfolioInsights'

const pos = (symbol: string, sector: string, current_value: number) => ({ symbol, sector, current_value }) as DetailedPosition
const closed = (over: Partial<ClosedBlock> = {}): ClosedBlock => ({
  count: 2, wins: 1, losses: 1, win_rate_pct: 50, net: 300, avg_win: 500, avg_loss: -200,
  best: { symbol: 'FICTOA', net: 500 }, worst: { symbol: 'FICTOB', net: -200 }, ...over,
})

describe('Portfolio insights cards', () => {
  it('draws the allocation ring with every stock named', () => {
    const html = renderToStaticMarkup(<AllocationCard rows={[pos('AAA', 'Banks', 700), pos('BBB', 'IT', 300)]} />)
    expect(html).toContain('Where your money is')
    expect(html).toContain('AAA')
    expect(html).toContain('70%')
    expect(html).toContain('By sector')
  })

  it('shows nothing when no money is held', () => {
    expect(renderToStaticMarkup(<AllocationCard rows={[]} />)).toBe('')
  })

  it('shows the closed-trade count, win rate and total from the server block', () => {
    const html = renderToStaticMarkup(<ClosedScoreboard closed={closed()} />)
    expect(html).toContain('Trades closed')
    expect(html).toContain('1 won · 1 lost')
    expect(html).toContain('50%')
    expect(html).toContain('₹300')
    expect(html).toContain('best FICTOA')
  })

  it('a null rate (nothing finished) says "No finished trades yet", never 0', () => {
    const html = renderToStaticMarkup(<ClosedScoreboard closed={closed({ count: 0, wins: 0, losses: 0, win_rate_pct: null, net: 0, avg_win: null, avg_loss: null, best: null, worst: null })} />)
    expect(html).toContain('No finished trades yet')
    expect(html).not.toContain('0%')
  })

  it('without the block (older server) it says Not available and works nothing out', () => {
    expect(renderToStaticMarkup(<ClosedScoreboard closed={undefined} />)).toContain('Not available')
  })
})

describe('Add and Sell stay on the existing paper paths', () => {
  it('still sells through closePosition and buys through testerPaperBuy only', () => {
    expect(paperSource).toContain("api.closePosition(id, 'MANUAL')")
    expect(paperSource).toContain('api.testerPaperBuy(')
    expect(paperSource).not.toMatch(/api\.(placeOrder|realBuy|realSell|kite)/i)
  })
})
