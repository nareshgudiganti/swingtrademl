import { Suspense } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'

import { PageLoading, lazyPage, reloadOnceForMissingFile } from './lazyPage'

function store(start: Record<string, string> = {}) {
  const m = new Map(Object.entries(start))
  return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), m }
}

describe('lazyPage', () => {
  it('shows "Loading…" until the screen has arrived, then draws the screen with its props', async () => {
    const Hello = ({ name }: { name: string }) => <b>Hello {name}</b>
    const load = vi.fn(async () => ({ default: Hello }))
    const Page = lazyPage(load)
    const tree = () => renderToStaticMarkup(<Suspense fallback={<PageLoading />}><Page name="Asha" /></Suspense>)

    expect(tree()).toContain('Loading…')
    await Page.preload()
    expect(tree()).toBe('<b>Hello Asha</b>')
    await Page.preload()
    expect(load).toHaveBeenCalledTimes(1) // fetched once, however often it is drawn or preloaded
  })

  it('a file that cannot be fetched (no browser to reload) shows a plain message, never a blank screen', async () => {
    const Page = lazyPage<object>(() => Promise.reject(new Error('Failed to fetch dynamically imported module')))
    await Page.preload()
    const html = renderToStaticMarkup(<Suspense fallback={<PageLoading />}><Page /></Suspense>)
    expect(html).toContain('This screen could not be loaded.')
    expect(html).toContain('Reload')
  })
})

describe('reloadOnceForMissingFile', () => {
  it('reloads the first time and remembers when', () => {
    const s = store()
    const reload = vi.fn()
    expect(reloadOnceForMissingFile(s, 100_000, reload)).toBe(true)
    expect(reload).toHaveBeenCalledTimes(1)
    expect(s.m.get('tm-page-file-reload')).toBe('100000')
  })

  it('does not reload again within 30 seconds (no reload loop), but may after that', () => {
    const s = store({ 'tm-page-file-reload': '100000' })
    const reload = vi.fn()
    expect(reloadOnceForMissingFile(s, 120_000, reload)).toBe(false)
    expect(reload).not.toHaveBeenCalled()
    expect(reloadOnceForMissingFile(s, 131_000, reload)).toBe(true)
    expect(reload).toHaveBeenCalledTimes(1)
  })

  it('never reloads when storage refuses (cannot tell if it already tried)', () => {
    const reload = vi.fn()
    const broken = { getItem: () => { throw new Error('denied') }, setItem: () => {} }
    expect(reloadOnceForMissingFile(broken, 1, reload)).toBe(false)
    expect(reload).not.toHaveBeenCalled()
  })
})
