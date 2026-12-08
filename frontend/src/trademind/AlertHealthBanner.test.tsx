import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import shellSource from './NewLookShell.tsx?raw'
import bannerSource from './AlertHealthBanner.tsx?raw'
import { AlertHealthBannerView } from './AlertHealthBanner'

const BANNER = {
  headline: "1 urgent Telegram alert didn't reach your phone",
  lines: ['About an order: Telegram was busy or down. We tried 3 times, then stopped.'],
  ids: ['a1'],
}

describe('AlertHealthBannerView', () => {
  it('renders nothing when there is no banner', () => {
    expect(renderToStaticMarkup(<AlertHealthBannerView banner={null} onAck={() => {}} />)).toBe('')
  })

  it('shows the headline, the plain-English line, a Got it button and the way to Admin', () => {
    const html = renderToStaticMarkup(
      <MemoryRouter>
        <AlertHealthBannerView banner={BANNER} onAck={() => {}} />
      </MemoryRouter>,
    )
    expect(html).toContain('role="alert"')
    expect(html).toContain('data-testid="alert-health-banner"')
    expect(html).toContain('1 urgent Telegram alert didn&#x27;t reach your phone')
    expect(html).toContain('About an order: Telegram was busy or down.')
    expect(html).toContain('Got it')
    expect(html).toContain('href="/trademind/admin"')
    expect(html).toContain('Check your phone and the market yourself')
  })
})

describe('wiring', () => {
  it('is shown to the owner only, in the new-look shell', () => {
    expect(shellSource).toContain('<AlertHealthBanner enabled={ownerConsole} />')
  })

  it('reads the owner endpoint and never writes to the server', () => {
    expect(bannerSource).toContain('api.adminAlertHealth')
    expect(bannerSource).not.toMatch(/\bpost\(|\bput\(|\bdel\(|useMutation/)
  })
})
