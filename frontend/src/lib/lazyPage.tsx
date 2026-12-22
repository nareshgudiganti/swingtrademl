// Screens load the first time they are opened (code splitting), so opening the app no longer downloads every
// screen at once. Each screen becomes its own file in the build; a short "Loading…" line shows while it arrives.
//
// If a screen's file cannot be fetched (most often: a deploy replaced the files while this tab was open), the page
// reloads once to pick up the new version. If it still fails, the screen says so in plain words with a Reload
// button, instead of going blank. Tests call preloadAllPages() first so every screen draws at once.
import { createElement, type ComponentType } from 'react'

type Loader<P> = () => Promise<{ default: ComponentType<P> }>
export type LazyPage<P> = ComponentType<P> & { preload: () => Promise<void> }

const RELOAD_KEY = 'tm-page-file-reload'
const RELOAD_WINDOW_MS = 30_000
const preloads: (() => Promise<void>)[] = []

/** Reload the page once for a missing screen file; false when a reload was already tried just now. */
export function reloadOnceForMissingFile(storage: Pick<Storage, 'getItem' | 'setItem'> | undefined, now: number, reload: () => void): boolean {
  try {
    const last = Number(storage?.getItem(RELOAD_KEY) ?? 0)
    if (now - last < RELOAD_WINDOW_MS) return false
    storage?.setItem(RELOAD_KEY, String(now))
  } catch {
    return false // storage refused: do not risk a reload loop
  }
  reload()
  return true
}

export function PageLoadFailed() {
  return (
    <div className="tm-page" role="alert" data-testid="page-load-failed">
      <p>This screen could not be loaded. Check your internet connection, then reload the page.</p>
      <button type="button" className="tm-btn" onClick={() => window.location.reload()}>
        Reload
      </button>
    </div>
  )
}

export function PageLoading() {
  return (
    <p className="tm-dim" role="status" data-testid="page-loading" style={{ padding: '1rem' }}>
      Loading…
    </p>
  )
}

/** A screen that loads on first use. Render it inside a <Suspense fallback={<PageLoading />}>. */
export function lazyPage<P extends object>(load: Loader<P>): LazyPage<P> {
  let loaded: ComponentType<P> | undefined
  let pending: Promise<void> | undefined
  const preload = () =>
    (pending ??= load().then(
      (m) => {
        loaded = m.default
      },
      () => {
        const tried = typeof window !== 'undefined' && reloadOnceForMissingFile(window.sessionStorage, Date.now(), () => window.location.reload())
        if (!tried) loaded = PageLoadFailed as ComponentType<P>
        // While the reload happens, keep showing "Loading…".
        else return new Promise<void>(() => {})
      },
    ))
  function Page(props: P) {
    if (loaded) return createElement(loaded, props)
    throw preload() // Suspense shows the fallback until the file has arrived
  }
  preloads.push(preload)
  return Object.assign(Page, { preload })
}

/** Load every lazy screen now (tests, so a whole route tree draws in one pass). */
export function preloadAllPages(): Promise<void[]> {
  return Promise.all(preloads.map((p) => p()))
}
