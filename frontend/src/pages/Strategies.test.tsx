// G11 (V2-M01-T03): the server refuses to delete a strategy that has past signals (409). The page shows that sentence.
import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import { ApiError } from '../api/client'
import pageSource from './Strategies.tsx?raw'
import ActionNotice from '../components/ActionNotice'

const SERVER_409 =
  "This strategy has past trade signals, so it can't be deleted. Deactivate it instead; its history is kept."

describe('Strategies: a refused action is shown, not silent', () => {
  it("shows the server's 409 sentence word for word, as an alert, with no 'Could not load' prefix", () => {
    const html = renderToString(<ActionNotice error={new ApiError(SERVER_409, 409)} />)
    expect(html).toContain('role="alert"')
    expect(html.replace(/&#x27;/g, "'")).toContain(SERVER_409)
    expect(html).not.toContain('Could not load')
  })

  it('shows the older "deactivate first" sentence the same way', () => {
    const html = renderToString(<ActionNotice error={new ApiError('Deactivate the strategy before deleting it', 409)} />)
    expect(html).toContain('Deactivate the strategy before deleting it')
  })

  it('falls back to a plain sentence for an error with no message', () => {
    expect(renderToString(<ActionNotice error={new ApiError('', 500)} />)).toContain('That did not work. Nothing was changed.')
    expect(renderToString(<ActionNotice error="oops" />)).toContain('That did not work. Nothing was changed.')
  })

  it('the page uses it for every failed action (create, activate, delete, scan), and keeps the load error box for loading', () => {
    expect(pageSource).toContain('<ActionNotice error={create.error ?? toggle.error ?? remove.error ?? scan.error} />')
    expect(pageSource).toContain('<ErrorBox error={strategies.error} />')
  })
})
