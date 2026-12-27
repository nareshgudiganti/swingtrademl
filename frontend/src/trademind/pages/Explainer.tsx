// The owner's explainer (TM-064, V2-M04-T04): ask a question, read the stored answer with its sources. Owner only and
// switched off by default. Read only: it has no link to an order, alert or setting. The question stays in this page's
// memory (never in the address, browser storage or the query cache) and the server does not save it.
import { useRef, useState, type FormEvent } from 'react'

import { api } from '../../api/client'
import { useMyCapabilities } from '../../lib/capabilities'
import { askErrorText, canRate, dayText, EXAMPLE_QUESTIONS, explainerOn, fullyCited, SWITCHED_OFF } from '../explainer'
import type { ExplainerAnswer } from '../explainerTypes'
import { QueryState } from '../PageState'
import { Card } from '../ui'
import '../explainer.css'

export default function Explainer() {
  const caps = useMyCapabilities()
  return (
    <div className="tm-page tm-explain" data-testid="explainer">
      <Card title="Explainer" sub="Owner only · Read only · Answers come from what TradeMind has stored">
        <QueryState q={caps} what="the explainer">
          {(data) => (explainerOn(data) ? <AskForm /> : <p className="tm-dim" data-testid="explainer-off">{SWITCHED_OFF} Nothing is broken.</p>)}
        </QueryState>
      </Card>
    </div>
  )
}

export function AskForm() {
  const [question, setQuestion] = useState('')
  const [busy, setBusy] = useState(false)
  const [reply, setReply] = useState<ExplainerAnswer | null>(null)
  const [error, setError] = useState<string | null>(null)
  const box = useRef<HTMLTextAreaElement>(null)

  async function ask(e: FormEvent) {
    e.preventDefault()
    if (busy || !question.trim()) return
    setBusy(true)
    setError(null)
    setReply(null)
    try {
      setReply(await api.askExplainer(question.trim()))
    } catch (err) {
      setError(askErrorText(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <p>
        It explains words, rules and what the nightly run stored about a stock. It gives no advice and knows nothing
        about your own holdings. It understands a fixed set of questions, so a different wording may get no answer.
      </p>
      <form onSubmit={ask}>
        <label className="tm-strong" htmlFor="explainer-question">Your question</label>
        <textarea
          id="explainer-question"
          ref={box}
          className="tm-input tm-explain-box"
          rows={2}
          value={question}
          autoComplete="off"
          aria-describedby="explainer-privacy"
          onChange={(e) => setQuestion(e.target.value)}
        />
        <p className="tm-note" id="explainer-privacy">Your question is not saved. There is a daily limit.</p>
        <button type="submit" className="tm-btn" disabled={busy || !question.trim()}>
          {busy ? 'Looking it up…' : 'Ask'}
        </button>
      </form>
      <div className="tm-explain-examples" role="group" aria-label="Example questions">
        <span className="tm-dim">Try:</span>
        {EXAMPLE_QUESTIONS.map((q) => (
          <button
            key={q}
            type="button"
            className="tm-btn tm-btn-ghost"
            onClick={() => {
              setQuestion(q)
              box.current?.focus()
            }}
          >
            {q}
          </button>
        ))}
      </div>
      <div aria-live="polite" aria-busy={busy} data-testid="explainer-reply">
        {error && <p className="tm-strong" data-testid="explainer-error">{error}</p>}
        {reply && <Answer a={reply} />}
      </div>
    </>
  )
}

export function Answer({ a }: { a: ExplainerAnswer }) {
  const answered = a.status === 'answered'
  // The server already refuses an uncited answer; if one ever arrived, it is not shown as fact.
  if (answered && !fullyCited(a)) return <p className="tm-strong">This answer arrived without its sources, so it is not shown.</p>
  const number = new Map(a.sources.map((s, i) => [s.id, i + 1]))
  return (
    <section className="tm-explain-answer" data-status={a.status} aria-label="Answer">
      <h4>{answered ? 'Answer' : 'No answer'}</h4>
      {answered ? (
        <p>
          {a.sentences.map((s, i) => (
            <span key={i}>
              {s.text}
              <sup className="tm-explain-cite"><span className="tm-sr-only"> source </span>{number.get(s.source)}</sup>{' '}
            </span>
          ))}
        </p>
      ) : (
        <p>{a.answer}</p>
      )}
      {answered && a.as_of && <p className="tm-note">As of {dayText(a.as_of)}.</p>}
      {a.note && <p className="tm-note">{a.note}</p>}
      {answered && (
        <>
          <h5 id="explainer-sources">Where this comes from</h5>
          <ol className="tm-explain-sources" aria-labelledby="explainer-sources">
            {a.sources.map((s) => (
              <li key={s.id}>{s.label}{s.as_of && `, ${dayText(s.as_of)}`}</li>
            ))}
          </ol>
        </>
      )}
      <p className="tm-note">{a.disclaimer}</p>
      {canRate(a) && <Helpful />}
    </section>
  )
}

/** One press per answer. Only a number is kept: not the question, the answer or who pressed. */
function Helpful() {
  const [state, setState] = useState<'ask' | 'sending' | 'counted' | 'failed'>('ask')
  async function send(helpful: boolean) {
    setState('sending')
    try {
      setState((await api.explainerFeedback(helpful)).counted ? 'counted' : 'failed')
    } catch {
      setState('failed')
    }
  }
  if (state === 'counted') return <p className="tm-dim">Thank you. Only a count was kept.</p>
  return (
    <div className="tm-explain-examples" role="group" aria-label="Was this helpful?">
      <span className="tm-dim">{state === 'failed' ? 'That was not counted. Try again?' : 'Was this helpful?'}</span>
      <button type="button" className="tm-btn tm-btn-ghost" disabled={state === 'sending'} onClick={() => void send(true)}>Helpful</button>
      <button type="button" className="tm-btn tm-btn-ghost" disabled={state === 'sending'} onClick={() => void send(false)}>Not helpful</button>
    </div>
  )
}
