import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { InputDescription } from '../api/types'
import InputDescriptions from './InputDescriptions'

const rows: InputDescription[] = [
  { name: 'rsi_14', description: 'A 0 to 100 score of up-days.', described: true },
  { name: 'mystery', description: 'No description yet', described: false },
]

describe('InputDescriptions', () => {
  it('lists every input with its plain-English line, collapsed by default', () => {
    const html = renderToStaticMarkup(<InputDescriptions items={rows} />)
    expect(html).toContain('<details')
    expect(html).not.toContain('<details open')
    expect(html).toContain('What the model looks at (2 inputs, 1 without a description yet)')
    expect(html).toContain('rsi_14')
    expect(html).toContain('A 0 to 100 score of up-days.')
    expect(html).toContain('mystery')
    expect(html).toContain('No description yet')
  })

  it('says how many inputs have no description yet', () => {
    const html = renderToStaticMarkup(<InputDescriptions items={rows} />)
    expect(html).toContain('1 without a description yet')
    const all = renderToStaticMarkup(<InputDescriptions items={rows.slice(0, 1)} />)
    expect(all).not.toContain('without a description')
    expect(all).toContain('(1 input)')
  })

  it('shows a plain note when the list is missing or empty', () => {
    for (const items of [undefined, null, []]) {
      const html = renderToStaticMarkup(<InputDescriptions items={items} />)
      expect(html).toContain('Input list not recorded for this model.')
      expect(html).not.toContain('<details')
    }
  })
})
