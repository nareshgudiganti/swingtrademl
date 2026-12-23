import { ApiError } from '../api/client'

/** A refused action (delete, activate, create, scan): the server's own sentence, as it wrote it, with no "Could not load" prefix. */
export default function ActionNotice({ error }: { error: unknown }) {
  const sentence =
    error instanceof ApiError || error instanceof Error ? error.message : 'That did not work. Nothing was changed.'
  return (
    <div className="banner banner-warn" role="alert" data-testid="strategy-action-error">
      {sentence || 'That did not work. Nothing was changed.'}
    </div>
  )
}
