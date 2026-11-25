// Question history: each question with its spoken answer (after the safety filter), the route
// (now / past), the frames it used with their search scores, and the time each step took.
// A text box asks a question from the dashboard (the phone asks by voice). Updated live from
// `question.answered` events. Clicking a source thumbnail opens the frame detail panel.
import { useEffect, useState, type FormEvent } from 'react'
import type { EventStream } from '../status/events.ts'
import { FrameDetailPanel } from '../timeline/FrameDetailPanel.tsx'
import {
  askQuestion,
  describeClient,
  describeLatency,
  describeSource,
  describeVoice,
  fetchHistory,
  mergeAnswers,
  retryLabel,
  statusLabel,
  type AnswerItem,
} from './questions.ts'

export function QuestionHistory({ events }: { events: EventStream }) {
  const { subscribe, connected } = events
  const [items, setItems] = useState<AnswerItem[]>([])
  const [error, setError] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  const [asking, setAsking] = useState(false)
  const [selected, setSelected] = useState<string | null>(null)
  const [reloadTick, setReloadTick] = useState(0)

  useEffect(() => {
    let cancelled = false
    fetchHistory()
      .then((loaded) => {
        if (cancelled) return
        setItems((prev) => mergeAnswers(prev, loaded))
        setError(null)
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err))
      })
    return () => {
      cancelled = true
    }
  }, [connected, reloadTick])

  useEffect(
    () =>
      subscribe((event) => {
        if (event.type === 'question.answered') setReloadTick((tick) => tick + 1)
      }),
    [subscribe],
  )

  async function onAsk(event: FormEvent) {
    event.preventDefault()
    const text = draft.trim()
    if (!text || asking) return
    setAsking(true)
    try {
      const answer = await askQuestion(text)
      setItems((prev) => mergeAnswers(prev, [answer]))
      setDraft('')
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setAsking(false)
    }
  }

  return (
    <section className="panel questions">
      <h2>
        Questions <span className="badge">{items.length} shown</span>
      </h2>
      <form className="ask-form" onSubmit={onAsk}>
        <label htmlFor="ask-text" className="visually-hidden">
          Question
        </label>
        <input
          id="ask-text"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder="Ask in English or French, e.g. What was written on the wall earlier?"
          maxLength={500}
        />
        <button type="submit" disabled={asking || !draft.trim()}>
          {asking ? 'Asking…' : 'Ask'}
        </button>
      </form>
      {error && <p role="alert" className="token-error">{error}</p>}
      {selected && <FrameDetailPanel frameId={selected} refreshKey={0} onClose={() => setSelected(null)} />}
      {items.length === 0 ? (
        <p className="timeline-empty">No questions yet.</p>
      ) : (
        <ol className="question-list">
          {items.map((item) => {
            const note = statusLabel(item.status)
            return (
              <li key={item.question_id} className="question-item">
                <p className="question-text">
                  <span className="badge">{item.intent}</span> <span className="badge">{item.language}</span>{' '}
                  {item.question}
                  <time dateTime={item.asked_at} className="question-time">
                    {new Date(item.asked_at).toLocaleTimeString()}
                  </time>
                </p>
                <p className="answer-text">
                  {item.answer}
                  {item.uncertain && <span className="badge bad">not sure</span>}
                  {note && <span className="badge bad">{note}</span>}
                  {item.safety_rewritten && <span className="badge bad">safety filter rewrote it</span>}
                  {retryLabel(item) && <span className="badge">{retryLabel(item)}</span>}
                </p>
                {item.sources.length > 0 && (
                  <ol className="source-list">
                    {item.sources.map((source) => (
                      <li key={`${source.rank}-${source.kind}`}>
                        {source.thumb_url && source.frame_id ? (
                          <button
                            type="button"
                            className="timeline-thumb"
                            aria-label={`Show source frame ${source.rank}`}
                            onClick={() => setSelected(source.frame_id)}
                          >
                            <img src={source.thumb_url} alt="" loading="lazy" />
                          </button>
                        ) : (
                          <span className="source-placeholder">{source.kind === 'live' ? 'live' : 'expired'}</span>
                        )}
                        <span className="timeline-caption">{describeSource(source)}</span>
                      </li>
                    ))}
                  </ol>
                )}
                {describeVoice(item) && <p className="question-meta">{describeVoice(item)}</p>}
                {describeClient(item.client_latency_ms) && (
                  <p className="question-meta">{describeClient(item.client_latency_ms)}</p>
                )}
                <p className="question-meta">
                  {item.provider}
                  {item.model ? ` (${item.model})` : ''} · {describeLatency(item.latency_ms)}
                </p>
              </li>
            )
          })}
        </ol>
      )}
    </section>
  )
}
