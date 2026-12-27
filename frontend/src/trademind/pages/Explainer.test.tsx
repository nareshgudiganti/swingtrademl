// TM-064: the owner's explainer screen, drawn from fictional answers. Clicking through it is e2e/explainer.spec.ts.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import { ApiError } from '../../api/client'
import type { MyCapabilities } from '../../lib/capabilities'
import { askErrorText, canRate, explainerOn, fullyCited } from '../explainer'
import type { ExplainerAnswer } from '../explainerTypes'
import { ADMIN_SECTION, visiblePages, visibleSections } from '../menu'
import { navPages, visibleNav } from '../newMenu'
import appSource from '../TradeMindApp.tsx?raw'
import pageSource from './Explainer.tsx?raw'
import Explainer, { Answer } from './Explainer'

const PATH = '/trademind/explainer'
const caps = (allowed?: boolean): MyCapabilities => ({
  plan: 'owner',
  unrestricted: true,
  previewing: false,
  capabilities: allowed === undefined ? {} : { 'assistant.ask': { allowed, reason: null } },
})
const ANSWER: ExplainerAnswer = {
  status: 'answered',
  kind: 'stock',
  answer: 'One. Two.',
  sentences: [{ text: 'One.', source: 'b' }, { text: 'Two.', source: 'a' }],
  sources: [{ id: 'a', label: 'Demo glossary', as_of: null }, { id: 'b', label: 'Demo nightly run', as_of: '2026-10-22' }],
  as_of: '2026-10-22',
  note: 'Demo note.',
  disclaimer: 'Demo disclaimer.',
}

const draw = (node: ReactNode, seed?: MyCapabilities) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  if (seed) client.setQueryData(['me-capabilities'], seed)
  return renderToString(<QueryClientProvider client={client}><MemoryRouter>{node}</MemoryRouter></QueryClientProvider>).replace(/<!-- -->/g, '')
}
const text = (html: string) => html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ')

describe('switched off is the normal state', () => {
  it('counts anything but a clear yes from the server as off', () => {
    expect([caps(true), caps(false), caps(), undefined].map(explainerOn)).toEqual([true, false, false, false])
  })

  it('shows no question box while off', () => {
    const html = draw(<Explainer />, caps(false))
    expect(html).toContain('switched off')
    expect(html).not.toContain('<textarea')
    expect(draw(<Explainer />, caps(true))).toContain('<textarea')
  })

  it('is in neither menu while off, and only in the owner’s while on', () => {
    const classic = (owner: boolean, assistant?: boolean) => visibleSections(owner).flatMap((s) => visiblePages(s, owner, { assistant }).map((p) => p.to))
    const newLook = (owner: boolean, assistant?: boolean) => visibleNav(owner).flatMap((n) => navPages(n, owner, { assistant }).map((p) => p.to))
    for (const menu of [classic, newLook]) {
      expect(menu(true)).not.toContain(PATH)
      expect(menu(true, false)).not.toContain(PATH)
      expect(menu(false, true)).not.toContain(PATH)
      expect(menu(true, true).filter((to) => to === PATH)).toEqual([PATH])
    }
    expect(ADMIN_SECTION.pages.find((p) => p.to === PATH)).toMatchObject({ ownerOnly: true, assistant: true })
  })

  it('sends anyone else back to Today on the direct address', () => {
    expect(appSource).toContain('<Route path="explainer" element={ownerConsole ? <Explainer /> : <Navigate to="/trademind" replace />} />')
  })
})

describe('an answer', () => {
  it('numbers each sentence with its own source and lists the sources with their day', () => {
    const t = text(draw(<Answer a={ANSWER} />))
    expect(t).toMatch(/One\.\s+source 2\s+Two\.\s+source 1/)
    expect(t).toMatch(/Demo glossary Demo nightly run, 22 Oct 2026/)
    for (const w of ['As of 22 Oct 2026', 'Demo note.', 'Demo disclaimer.', 'Was this helpful?']) expect(t).toContain(w)
  })

  it('is not shown when a sentence has no listed source', () => {
    for (const bad of [{ ...ANSWER, sources: [] }, { ...ANSWER, sentences: [] }]) {
      expect(fullyCited(bad)).toBe(false)
      const t = text(draw(<Answer a={bad} />))
      expect(t).toContain('without its sources')
      expect(t).not.toContain('One.')
    }
  })

  it('shows a refusal as the server worded it, with no sources and no "as of"', () => {
    const t = text(draw(<Answer a={{ ...ANSWER, status: 'refused', kind: 'R1', answer: 'Demo refusal.', sentences: [], sources: [], as_of: null, note: null }} />))
    expect(t).toContain('No answer')
    expect(t).toContain('Demo refusal.')
    expect(t).not.toContain('Where this comes from')
  })

  it('draws stored text as text, never as markup', () => {
    const html = draw(<Answer a={{ ...ANSWER, sentences: [{ text: '<img src=x onerror=alert(1)>', source: 'a' }] }} />)
    expect(html).not.toContain('<img')
  })

  it('asks for a rating only when the question itself got a reply', () => {
    const rated = (['answered', 'refused', 'unsupported', 'limit', 'unavailable'] as const).map((status) => canRate({ ...ANSWER, status }))
    expect(rated).toEqual([true, true, true, false, false])
  })
})

describe('what the screen must not hold', () => {
  it('uses fixed words for a failed call, never the server’s text', () => {
    for (const status of [401, 403, 404, 422, 500]) expect(askErrorText(new ApiError('SERVER TEXT', status))).not.toContain('SERVER TEXT')
    expect(askErrorText(new ApiError('x', 404))).toContain('switched off')
    expect(askErrorText(new TypeError('network'))).toContain('try again')
  })

  it('keeps the question out of storage, the address and the query cache, and calls only the two explainer routes', () => {
    expect(pageSource).not.toMatch(/localStorage|sessionStorage|useMutation|useSearchParams|navigate\(|dangerouslySetInnerHTML|<Link/)
    expect([...pageSource.matchAll(/\bapi\.(\w+)/g)].map((m) => m[1])).toEqual(['askExplainer', 'explainerFeedback'])
  })
})
