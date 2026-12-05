// Admin's six entries and their page tabs, in both looks (design 2026-12-05).
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { beforeAll, describe, expect, it, vi } from 'vitest'

import { LOOK_KEY } from './look'
import { ADMIN_GROUPS } from './menu'
import TradeMindApp from './TradeMindApp'

const store = new Map<string, string>()
beforeAll(() => {
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, v),
    removeItem: (k: string) => void store.delete(k),
    clear: () => store.clear(),
  })
})

type Look = 'classic' | 'new'

function page(path: string, owner: boolean, look: Look): string {
  store.set(LOOK_KEY, look)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['plan'], { can_see_real_account: owner, unrestricted: owner, features: [] })
  return renderToString(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <TradeMindApp ownerConsole={owner} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

/** The links inside the element carrying this test id. */
function links(html: string, testid: string): { text: string; active: boolean }[] {
  // Both rows are a <nav> or <div> holding only links and spans, so the first closing tag of either ends them.
  const block = new RegExp(`data-testid="${testid}"[^>]*>([^]*?)</(?:nav|div)>`).exec(html)?.[1] ?? ''
  return [...block.matchAll(/<a ([^>]*)>([\s\S]*?)<\/a>/g)].map((m) => ({
    text: m[2]!.replace(/<[^>]+>/g, '').replace(/&amp;/g, '&').trim(),
    active: /class="[^"]*\bactive\b/.test(m[1]!),
  }))
}

describe.each(['classic', 'new'] as const)('Admin in the %s look', (look) => {
  it('shows six entries, with the current one marked', () => {
    const entries = links(page('/trademind/people', true, look), 'subnav')
    expect(entries.map((e) => e.text)).toEqual(ADMIN_GROUPS.map((g) => g.label))
    expect(entries.filter((e) => e.active).map((e) => e.text)).toEqual(['Settings'])
  })

  it('marks the right entry and tab deep inside a group', () => {
    const html = page('/trademind/golive', true, look)
    expect(links(html, 'subnav').filter((e) => e.active).map((e) => e.text)).toEqual(['Safety & Risk'])
    expect(links(html, 'admintabs').filter((e) => e.active).map((e) => e.text)).toEqual(['Go-live'])
  })

  it('shows the group tabs and the User Management heading', () => {
    const html = page('/trademind/people', true, look)
    expect(links(html, 'admintabs').map((e) => e.text)).toEqual(['Setup', 'Alerts', 'General Setup', 'People', 'Invites', 'Plans'])
    expect(html).toContain('User Management')
  })

  it('shows no tab row for Overview', () => {
    expect(page('/trademind/admin', true, look)).not.toContain('data-testid="admintabs"')
  })

  it.each(['/trademind/model-registry', '/trademind/horizon-picks'])('opens %s inside Admin for the owner only', (path) => {
    const html = page(path, true, look)
    expect(html).toContain('data-testid="admintabs"')
    expect(html).toContain(`data-admin-page="${path.split('/').pop()}"`)
    expect(page(path, false, look)).not.toContain('data-admin-page')
  })

  it('tells a screen reader which entry is current', () => {
    const marked = (path: string) =>
      [...page(path, true, look).matchAll(/<a ([^>]*)>([^<]*)<\/a>/g)]
        .filter((m) => /aria-current=/.test(m[1]!))
        .map((m) => `${m[2]}:${/aria-current="([^"]+)"/.exec(m[1]!)![1]}`)
    // On the entry's first page it is the current page; deeper in, the current entry of the set.
    expect(marked('/trademind/control')).toContain('Safety &amp; Risk:page')
    expect(marked('/trademind/golive')).toContain('Safety &amp; Risk:true')
    expect(marked('/trademind/golive').some((m) => m.startsWith('Overview:'))).toBe(false)
  })

  it('shows nothing to a non-owner', () => {
    const html = page('/trademind/people', false, look)
    expect(html).not.toContain('data-testid="admintabs"')
    expect(html).not.toContain('User Management')
  })
})
