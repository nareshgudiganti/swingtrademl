// #386: one reusable chain of connected circles for any sequence of stages or days. Every state has an icon and a
// word as well as a colour, so it reads without colour too. Display only; callers pass only recorded facts, never
// invented progress.

import './progressChain.css'

export type ChainState = 'done' | 'running' | 'waiting' | 'blocked' | 'failed' | 'pending' | 'skipped' | 'unavailable'

export type ChainNode = {
  key: string
  /** Short text under the circle, e.g. a date or a step name. */
  label: string
  /** Second line, e.g. the decision word. */
  sub?: string
  state: ChainState
  /** Full sentence for screen readers and the hover title. */
  detail?: string
  current?: boolean
}

export const CHAIN_ICON: Record<ChainState, string> = {
  done: '✓',
  running: '●',
  waiting: '…',
  blocked: '!',
  failed: '✕',
  pending: '',
  skipped: '–',
  unavailable: '?',
}

export const CHAIN_WORD: Record<ChainState, string> = {
  done: 'Done',
  running: 'Running',
  waiting: 'Waiting',
  blocked: 'Blocked',
  failed: 'Failed',
  pending: 'Not reached',
  skipped: 'Skipped',
  unavailable: 'Not saved',
}

export function ProgressChain({
  nodes,
  label,
  vertical = false,
  testId,
}: {
  nodes: ChainNode[]
  /** What the chain shows, read out to screen readers. */
  label: string
  vertical?: boolean
  testId?: string
}) {
  if (nodes.length === 0) return null
  return (
    <ol className={`pc-chain${vertical ? ' pc-vertical' : ''}`} aria-label={label} data-testid={testId}>
      {nodes.map((n) => (
        <li
          key={n.key}
          className="pc-node"
          data-state={n.state}
          data-current={n.current ? 'true' : undefined}
          aria-current={n.current ? 'step' : undefined}
          title={n.detail}
        >
          <span className="pc-dot" aria-hidden="true">
            {CHAIN_ICON[n.state]}
          </span>
          <span className="pc-label">{n.label}</span>
          {n.sub && <span className="pc-sub">{n.sub}</span>}
          <span className="pc-sr">{n.detail ?? `${n.label}: ${n.sub ?? CHAIN_WORD[n.state]}`}</span>
        </li>
      ))}
    </ol>
  )
}
