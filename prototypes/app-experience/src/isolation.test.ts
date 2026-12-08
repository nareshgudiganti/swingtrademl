// The prototype stays isolated (DEV-01 confirmation, 8 Dec 2026): no network, no API client, no real accounts, and the
// real app's build never sees it. These checks read the source files, so a later edit cannot quietly break that.
import { readdirSync, readFileSync, statSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

import { allowedFromFrontend, REUSE } from '../vite.config'

const here = path.dirname(fileURLToPath(import.meta.url))
const root = path.resolve(here, '..')
const frontend = path.resolve(root, '../../frontend')

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((f) => {
    const p = path.join(dir, f)
    return statSync(p).isDirectory() ? files(p) : /\.(tsx?|css)$/.test(f) && !/\.test\.tsx?$/.test(f) ? [p] : []
  })
}

const sources = files(here).map((p) => ({ p, text: readFileSync(p, 'utf8') }))

describe('prototype isolation', () => {
  it('makes no network or storage call', () => {
    for (const { p, text } of sources) {
      expect(text, p).not.toMatch(/\bfetch\(|XMLHttpRequest|WebSocket|EventSource|navigator\.sendBeacon|localStorage|sessionStorage|document\.cookie/)
    }
  })

  it('the build guard refuses the app API client and live hooks', () => {
    expect(allowedFromFrontend(path.join(frontend, 'src/api/client.ts'))).toBe(false)
    expect(allowedFromFrontend(path.join(frontend, 'src/trademind/live.ts'))).toBe(false)
    expect(allowedFromFrontend(path.join(frontend, 'src/trademind/scoreText.ts'))).toBe(true)
  })

  it('imports from the real app only the files in the REUSE list', () => {
    for (const { p, text } of sources) {
      for (const m of text.matchAll(/(?:import|from)\s+['"]([^'"]+)['"]/g)) {
        const spec = m[1]!
        if (!spec.startsWith('.')) continue
        const target = path.resolve(path.dirname(p), spec)
        const candidates = [target, `${target}.ts`, `${target}.tsx`]
        const fromApp = candidates.some((c) => c.toLowerCase().startsWith(frontend.toLowerCase() + path.sep))
        if (fromApp) expect(candidates.some((c) => allowedFromFrontend(c)), `${p} imports ${spec}`).toBe(true)
      }
    }
  })

  it('reuses only app files that have no network code of their own', () => {
    for (const f of REUSE) {
      const text = readFileSync(f, 'utf8')
      expect(text, f).not.toMatch(/\bfetch\(|api\/client|useQuery|localStorage/)
      for (const m of text.matchAll(/^import\s+(?!type\b)[^'"]*['"]([^'"]+)['"]/gm)) expect(m[1], `${f} imports code`).toMatch(/^react/)
    }
  })

  it('the real app build, type check and tests do not include the prototype', () => {
    const vite = readFileSync(path.join(frontend, 'vite.config.ts'), 'utf8')
    const tsconfig = readFileSync(path.join(frontend, 'tsconfig.json'), 'utf8')
    const vitest = readFileSync(path.join(frontend, 'vitest.config.ts'), 'utf8')
    for (const t of [vite, tsconfig, vitest]) expect(t).not.toMatch(/prototypes/)
    expect(JSON.parse(tsconfig).include).toEqual(['src', 'vite.config.ts'])
  })

  it('has no button or link that places, approves or sends anything', () => {
    for (const { p, text } of sources) {
      expect(text, p).not.toMatch(/>\s*(Buy|Sell now|Place order|Approve|Execute|Send order|Connect broker)\s*</i)
    }
  })
})
