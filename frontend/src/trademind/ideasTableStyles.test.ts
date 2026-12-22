// The ideas table is drawn by Today and Discover. Screens load on their own since #1103, so a shared component has to import the
// stylesheet it uses; otherwise the first screen to draw it (Today) shows it unstyled until Discover has been opened.
import { describe, expect, it } from 'vitest'

import source from './IdeasTable.tsx?raw'

describe('IdeasTable styles', () => {
  it('imports the stylesheet that defines the tmn-w2-* classes it draws', () => {
    expect(source).toMatch(/^import '\.\/newlook-w2\.css'/m)
    for (const cls of ['tmn-w2-table', 'tmn-w2-tablebox', 'tmn-w2-stop', 'tmn-w2-why']) {
      expect(source).toContain(cls)
    }
  })
})
