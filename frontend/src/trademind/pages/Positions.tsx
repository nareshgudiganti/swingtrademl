import { useEffect, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'

import { api } from '../../api/client'
import type { BrainDecision, DetailedPosition } from '../../api/types'
import { strategyLabel } from '../../lib/tiers'
import { formatDate } from '../../lib/format'
import { finalWord, holdingsFrom, useLatestRun, useMarketSession, useTrack } from '../live'
import { wordTagColor, wordTone } from '../vocab'
import type { GlossaryKey } from '../vocab'
import { Term, WordTag } from '../term'
import { PageState, StaleNotice } from '../PageState'
import { pickState } from '../stateRules'
import { BrainGate, Card, CheckItem, Icon, Seg, Tabs, Tag, inr, signed, toneClass } from '../ui'
import { PositionBand } from '../PositionBand'
import { Confirm } from '../Confirm'
import ScoreTrail from '../ScoreTrail'
import { SCORE_HINT, decisionScore, scoreLabel, withoutScorePercent } from '../scoreText'
import { halfText, plan } from '../tradingRules'
import { hasPrice, priceText, retPct, returnText } from './PositionParts'
import { priceUnavailableText } from '../../lib/priceUnavailable'

const TABS = ['Position Overview', 'Re-evaluation & Exit', 'Notes'] as const
type TabId = (typeof TABS)[number]

const NOTES_KEY = 'tm_position_notes'

function readNotes(symbol: string) {
  try {
    return (JSON.parse(localStorage.getItem(NOTES_KEY) ?? '{}') as Record<string, string>)[symbol] ?? ''
  } catch {
    return ''
  }
}

function writeNotes(symbol: string, text: string) {
  try {
    const all = JSON.parse(localStorage.getItem(NOTES_KEY) ?? '{}') as Record<string, string>
    all[symbol] = text
    localStorage.setItem(NOTES_KEY, JSON.stringify(all))
  } catch {
    /* storage blocked — notes simply don't persist */
  }
}

/** The fixed plan every TRADE is held to, applied to this position's real
 * entry price and real decision levels — never a guessed number. */
function ExitPlan({ decision, pos }: { decision: BrainDecision; pos: DetailedPosition | undefined }) {
  const entry = pos?.entry_price ?? null
  const steps = [
    {
      step: 'First target',
      k: 'half_out' as GlossaryKey,
      price:
        entry != null
          ? `₹${inr(entry * (1 + plan().halfPct / 100), 0)} (rule: entry ${halfText()})`
          : `Rule: entry ${halfText()}`,
      action: 'Sell half, lock in profit',
      icon: <Icon.Target />,
    },
    {
      step: 'Protect the rest',
      price: entry != null ? `Move stop to ₹${inr(entry, 0)}` : 'Move stop to your entry price',
      action: 'Worst case: break even',
      icon: <Icon.Shield />,
    },
    {
      step: 'Final target',
      k: 'target' as GlossaryKey,
      price: decision.target != null ? `₹${inr(decision.target, 0)}` : '—',
      action: 'Sell the rest',
      icon: <Icon.Target />,
    },
    {
      step: 'Stop loss',
      k: 'stop_loss' as GlossaryKey,
      price: decision.stop != null ? `₹${inr(decision.stop, 0)}` : '—',
      action: 'Sell everything, no questions',
      icon: <Icon.X />,
    },
    {
      step: 'Time stop',
      k: 'horizon' as GlossaryKey,
      price: pos?.entry_at
        ? `by ${formatDate(new Date(new Date(pos.entry_at).getTime() + 30 * 86_400_000).toISOString())}`
        : 'Rule: 30 calendar days after entry',
      action: 'Sell if nothing has happened by then',
      icon: <Icon.Clock />,
    },
  ]
  return (
    <div className="tm-chain">
      {steps.map((s, i) => (
        <div key={s.step} className={`tm-chain-step ${i === 3 ? 'tm-final' : ''}`}>
          <span className="tm-chain-dot">{s.icon}</span>
          <div>
            <div className="tm-chain-title">
              {s.k ? <Term k={s.k}>{s.step}</Term> : s.step} · <span className="tm-num">{s.price}</span>
            </div>
            <div className="tm-chain-sub">{s.action}</div>
          </div>
        </div>
      ))}
    </div>
  )
}

export default function Positions() {
  return (
    <BrainGate>
      <PositionsBody />
    </BrainGate>
  )
}

/** Plain-words owner of a position row, for the close buttons and dialog. */
function ownerOf(strategyName: string | null) {
  if (strategyName === 'brain') return 'the brain'
  return strategyName ? `version 1 (${strategyLabel(strategyName)})` : 'version 1'
}

function PositionsBody() {
  const { symbol: urlSymbol } = useParams()
  const navigate = useNavigate()
  const latest = useLatestRun()
  const positions = useQuery({ queryKey: ['positions'], queryFn: api.positions })
  const status = useQuery({ queryKey: ['status'], queryFn: api.status })
  const queryClient = useQueryClient()
  const [closing, setClosing] = useState(false)
  const [closedMsg, setClosedMsg] = useState<string | null>(null)
  const [pickedId, setPickedId] = useState<number | null>(null)

  const run = latest.data
  const holdings = run ? holdingsFrom(run) : []
  // A symbol in the URL that isn't one of today's holdings is never a
  // silent fallback to holdings[0] — that would show the wrong stock
  // without saying so (M4). No symbol in the URL still defaults to the
  // first holding, same as AIDecision defaults to the first idea.
  const selected = urlSymbol ? holdings.find((h) => h.symbol === urlSymbol) : holdings[0]
  const track = useTrack(selected?.symbol)

  const [tab, setTab] = useState<TabId>('Position Overview')
  const [notes, setNotes] = useState('')
  // Called before the early return below, so the hooks always run in the same order.
  const market = useMarketSession()

  useEffect(() => {
    if (selected) setNotes(readNotes(selected.symbol))
  }, [selected?.symbol])

  if (!selected) {
    return (
      <div className="tm-page">
        <Card title={urlSymbol ? 'Not one of your holdings' : 'No positions'}>
          <PageState
            kind="empty"
            reason={
              urlSymbol
                ? `${urlSymbol} is not one of the bot's holdings in the brain's last run.`
                : "The bot holds no paper shares in the brain's last run. When it buys, they will show here."
            }
          />
        </Card>
      </div>
    )
  }

  // The brain's decision carries no position id or strategy, so match on the
  // symbol — and when version 1 and the brain both hold it, never guess: the
  // owner picks which row to close.
  const matches = (positions.data ?? []).filter((p) => p.symbol === selected.symbol)
  const pos = matches.find((p) => p.id === pickedId) ?? (matches.length === 1 ? matches[0] : undefined)
  const isReal = status.data?.trading_mode === 'live'
  const priceState = pickState(positions)
  const realButClosed = isReal && market.data != null && market.data.state !== 'open'
  const moneyKind = status.data ? (isReal ? 'REAL money' : 'practice money (paper trading)') : null

  async function closeNow(id: number) {
    const res = await api.closePosition(id)
    setClosedMsg([res.message || 'Sell order placed.', res.detail].filter(Boolean).join(' '))
    setPickedId(null)
    // A close writes a trade and moves cash, so everything that shows them is stale.
    for (const key of ['positions', 'summary', 'trades', 'status', 'holdings', 'brainLatest']) {
      queryClient.invalidateQueries({ queryKey: [key] })
    }
  }

  const details = (
    <Card title="Position Details">
      {priceState !== 'ready' && priceState !== 'empty' ? (
        <PageState kind={priceState} what="the live price" error={positions.error} onRetry={positions.refetch} />
      ) : (
        <StaleNotice q={positions} />
      )}
      {positions.data !== undefined && (
        <dl className="tm-kv">
          <dt>Entry Price</dt>
          <dd>{pos ? `₹${inr(pos.entry_price)}` : '—'}</dd>
          <dt>Current Price</dt>
          <dd>{pos ? priceText(pos) : '—'}</dd>
          <dt>P&amp;L</dt>
          <dd className={pos && hasPrice(pos) ? toneClass(pos.unrealized_pnl_pct ?? 0) : undefined}>
            {pos ? returnText(pos) : '—'}
          </dd>
          <dt>Quantity</dt>
          <dd>{pos ? pos.quantity : '—'}</dd>
          <dt>Target Price</dt>
          <dd className="tm-pos">{selected.target != null ? `₹${inr(selected.target, 0)}` : '—'}</dd>
          <dt>Stop Loss</dt>
          <dd className="tm-neg">{selected.stop != null ? `₹${inr(selected.stop, 0)}` : '—'}</dd>
          <dt>Horizon</dt>
          <dd style={{ color: 'var(--tm-violet)' }}>up to {selected.horizon_days} trading days</dd>
        </dl>
      )}
      {pos?.sell_status && (
        <p data-testid="sell-status" style={{ margin: '0.6rem 0 0' }}>
          <Tag tone={pos.sell_status === 'SELL review required' ? 'red' : 'amber'}>{pos.sell_status}</Tag>
        </p>
      )}
      {pos &&
        ((pos.score_trail?.length ?? 0) > 0 || (!pos.score_from_trail && pos.last_confidence != null)) && (
        <div style={{ marginTop: '0.9rem' }}>
          <div className="tm-dim" style={{ marginBottom: '0.4rem' }}>
            {pos.score_from_trail ? 'Strength score, day by day' : 'Strength score since you bought it'}
          </div>
          <ScoreTrail p={pos} />
        </div>
      )}
    </Card>
  )

  const triggers = (
    <Card glow title="What the Brain Is Watching" sub="The reasons behind today's word — re-checked on the brain's next run">
      {selected.reasons.length === 0 ? (
        <p className="tm-dim">No specific reasons recorded for this decision.</p>
      ) : (
        <div className="tm-rows">
          {selected.reasons.map((r, i) => (
            <CheckItem key={i} tone={wordTone(finalWord(selected))}>
              {withoutScorePercent(r)}
            </CheckItem>
          ))}
        </div>
      )}
    </Card>
  )

  return (
    <div className="tm-page">
      <div className="tm-toolbar">
        <Seg
          small
          active={selected.symbol}
          onChange={(s) => navigate(`/trademind/positions/${s}`)}
          options={holdings.map((h) => ({
            id: h.symbol,
            label: <>{h.symbol} <Tag tone={wordTagColor(finalWord(h))}>{finalWord(h)}</Tag></>,
          }))}
        />
      </div>

      <div className="tm-flex tm-wrap" style={{ marginBottom: '0.8rem', gap: '0.9rem' }}>
        <span className="tm-icon-badge" style={{ borderColor: 'rgba(79,140,255,.6)', color: 'var(--tm-blue)' }}>
          <Icon.Target />
        </span>
        <span style={{ fontSize: '1.25rem', fontWeight: 700 }}>{selected.symbol}</span>
        {pos && (
          <>
            <span className="tm-num" style={{ fontSize: '1.1rem', fontWeight: 600 }}>
              {priceText(pos)}
            </span>
            <span className={`tm-num ${hasPrice(pos) ? toneClass(pos.unrealized_pnl_pct ?? 0) : 'tm-dim'}`} style={{ fontWeight: 600 }}>
              {hasPrice(pos) ? signed(retPct(pos)) : ''}
            </span>
          </>
        )}
        <WordTag word={finalWord(selected)} />
        {decisionScore(selected) != null && (
          <Term k="model_score">
            <span title={SCORE_HINT}>
              <Tag tone="violet">{scoreLabel(decisionScore(selected))}</Tag>
            </span>
          </Term>
        )}
      </div>

      {matches.length > 1 && !pos && (
        <div className="tm-action-row" style={{ flexDirection: 'column', alignItems: 'flex-start' }}>
          <span className="tm-dim">
            {selected.symbol} is held in {matches.length} places. Choose which one to close:
          </span>
          {matches.map((m) => (
            <button key={m.id} className="tm-btn tm-btn-danger" onClick={() => { setPickedId(m.id); setClosing(true) }}>
              Close {m.quantity} shares held by {ownerOf(m.strategy_name)}, bought {formatDate(m.entry_at)}
            </button>
          ))}
        </div>
      )}
      {pos && (
        <div className="tm-action-row">
          <button className="tm-btn tm-btn-danger" onClick={() => setClosing(true)}>
            Close this position
          </button>
          <span className="tm-dim tm-action-hint">
            Sells all {pos.quantity} shares held by {ownerOf(pos.strategy_name)}, at the market price.
          </span>
        </div>
      )}
      {closedMsg && <p className="tm-pos tm-action-msg">{closedMsg}</p>}
      {closing && pos && (
        <Confirm
          danger
          title={`Sell all of ${pos.symbol}?`}
          confirmLabel={`Sell ${pos.quantity} shares now`}
          onConfirm={() => closeNow(pos.id)}
          onClose={() => { setClosing(false); setPickedId(null) }}
        >
          This sends a sell order now for all {pos.quantity} shares of {pos.symbol} held by {ownerOf(pos.strategy_name)}
          (bought {formatDate(pos.entry_at)}), at the market price ({hasPrice(pos) ? `about ₹${inr(pos.current_price ?? 0)} a share` : priceUnavailableText(pos.price_as_of)}).{' '}
          {realButClosed && market.data
            ? `The market is closed right now (${market.data.plain.replace(/^Market closed · /, '')}), so a real-money sale cannot be sent until then. `
            : ''}
          {isReal
            ? 'Do this while the market is open (9:15 am to 3:30 pm on weekdays): outside those hours Zerodha may refuse the order, and nothing is sold.'
            : 'Outside market hours the practice sale uses the last known price.'}{' '}
          {moneyKind ? `This uses ${moneyKind}.` : 'Could not check whether this is practice or real money.'} It cannot be undone.
        </Confirm>
      )}

      <Tabs tabs={TABS} active={tab} onChange={setTab} />

      {tab === 'Position Overview' && (
        <div className="tm-grid">
          <div className="tm-grid tm-cols-3">
            <Card className="tm-span-2" title="This Trade vs. Similar Past Trades">
              {track.isLoading && <p className="tm-dim">Loading…</p>}
              {track.isError && <p className="tm-dim">Not available right now.</p>}
              {track.data && (
                <PositionBand
                  track={track.data}
                  entry={pos?.entry_price}
                  target={selected.target}
                  stop={selected.stop}
                  horizonDays={selected.horizon_days}
                />
              )}
            </Card>
            {details}
          </div>
          {triggers}
        </div>
      )}

      {tab === 'Re-evaluation & Exit' && (
        <div className="tm-grid tm-cols-3">
          <Card glow className="tm-span-2" title="How this trade will end" sub="The plan is fixed when the trade opens — no guessing later">
            <ExitPlan decision={selected} pos={pos} />
          </Card>
          {details}
          <div className="tm-span-3">{triggers}</div>
        </div>
      )}

      {tab === 'Notes' && (
        <div className="tm-grid tm-cols-3">
          <Card className="tm-span-2" title="Your notes" sub="Saved in this browser only">
            <textarea
              className="tm-input"
              style={{ width: '100%', minHeight: 220, resize: 'vertical' }}
              placeholder="Why did you take this trade? Anything to remember?"
              value={notes}
              onChange={(e) => {
                setNotes(e.target.value)
                writeNotes(selected.symbol, e.target.value)
              }}
            />
          </Card>
          {details}
        </div>
      )}
    </div>
  )
}
