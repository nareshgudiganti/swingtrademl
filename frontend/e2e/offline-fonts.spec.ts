// The browser tests never reach the internet. index.html asks Google Fonts for the Inter font; the shared setup
// (support/test.ts) blocks that, so a test never waits on, or fails because of, an outside server, and text is
// always drawn with the same fallback font. This file proves the block works and nothing else leaves the machine.
import { mockApi } from './support/mockApi'
import { expect, openPage, test } from './support/test'

test('the app asks Google Fonts for Inter, the tests block it, and no other request leaves the test server', async ({ page, offlineFonts, baseURL }) => {
  const outside: string[] = []
  page.on('request', (r) => {
    const u = new URL(r.url())
    if (u.protocol.startsWith('http') && u.origin !== new URL(baseURL!).origin) outside.push(u.origin)
  })
  await mockApi(page, { role: 'member' })
  await page.addInitScript(() => localStorage.setItem('tm-look', 'new'))
  await openPage(page, '/trademind')
  await page.evaluate(() => document.fonts.ready)

  expect(offlineFonts.length, 'the Google Fonts stylesheet was asked for and blocked').toBeGreaterThan(0)
  expect(offlineFonts.every((u) => u.startsWith('https://fonts.googleapis.com/'))).toBe(true)
  // Blocked requests are still seen as requests: only the Google Fonts ones may go outside, and they never arrive.
  expect([...new Set(outside)].filter((o) => !/^https:\/\/fonts\.(googleapis|gstatic)\.com$/.test(o))).toEqual([])
  // The stylesheet never arrived, so no Inter font face exists on the page: text uses the fallback font.
  expect(await page.evaluate(() => [...document.fonts].some((f) => f.family.replace(/["']/g, '') === 'Inter'))).toBe(false)
})
