// Question history: each question with its spoken answer (after the safety filter), language,
// input and route, status badges, the phone's own timing, a stacked bar of the server's step
// times, and the source frames with their score parts (text, meaning, recency). An ask box sends
// a text question. Updated live from `question.answered` events; a new answer is announced to
// screen readers. Clicking a source thumbnail opens the frame drawer.
import { useEffect, useState, type FormEvent } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import type { EventStream } from '../status/events.ts'
import { FrameDetailSheet } from '../timeline/FrameDetailSheet.tsx'
import {
  askQuestion,
  describeClient,
  describePlayback,
  describeWarnings,
  describeLatency,
  describeSource,
  describeTts,
  describeVoice,
  fetchHistory,
  mergeAnswers,
  retryLabel,
  statusLabel,
  timingSegments,
  type AnswerItem,
} from './questions.ts'

// One colour per step group, repeated in the legend text (never colour alone).
const STEP_COLOR: Record<string, string> = {
  tts: '#f472b6',
  stt: '#8ab4ff',
  stt_decode: '#8ab4ff',
  model: '#fbbf24',
  model_retry: '#f87171',
  retry_wait: '#f87171',
  frames: '#4ade80',
  search: '#c084fc',
  embed: '#c084fc',
}

function TimingBar({ latency }: { latency: Record<string, number> }) {
  const segments = timingSegments(latency)
  if (segments.length === 0) return null
  return (
    <div>
      <div className="flex h-3 w-full overflow-hidden rounded-sm bg-muted" aria-hidden>
        {segments.map((segment) => (
          <span
            key={segment.step}
            title={`${segment.step} ${segment.ms} ms`}
            style={{ width: `${segment.percent}%`, background: STEP_COLOR[segment.step] ?? '#94a3b8' }}
          />
        ))}
      </div>
      <p className="mt-1 text-xs text-muted-foreground">{describeLatency(latency)}</p>
    </div>
  )
}

function AnswerCard({ item, onSource }: { item: AnswerItem; onSource: (frameId: string) => void }) {
  const note = statusLabel(item.status)
  const voice = describeVoice(item)
  const client = describeClient(item.client_latency_ms)
  const playbackLog = describePlayback(item.client_latency_ms) // 0.13.4
  const warningLog = describeWarnings(item.client_latency_ms)
  return (
    <li className="space-y-2 rounded-lg border p-3">
      <p className="flex flex-wrap items-baseline gap-2">
        {/* dir="auto": Arabic questions and answers read right to left (0.12.0) */}
        <span className="font-semibold">
          “<bdi dir="auto" lang={item.language}>{item.question}</bdi>”
        </span>
        <time dateTime={item.asked_at} className="ml-auto text-xs text-muted-foreground">
          {new Date(item.asked_at).toLocaleTimeString()}
        </time>
      </p>
      <p className="text-lg leading-snug">
        →{' '}
        <bdi dir="auto" lang={item.language}>
          {item.answer}
        </bdi>
      </p>
      <p className="flex flex-wrap gap-1.5">
        <Badge variant="outline">{item.language}</Badge>
        <Badge variant="outline">{item.input ?? 'text'}</Badge>
        <Badge variant="outline">{item.intent}</Badge>
        {item.uncertain && (
          <Badge variant="outline" className="text-warn">
            not sure
          </Badge>
        )}
        {note && (
          <Badge variant="outline" className={item.status === 'repeated' ? '' : 'text-bad'}>
            {note}
          </Badge>
        )}
        {item.safety_rewritten && (
          <Badge variant="outline" className="text-bad">
            safety filter rewrote it
          </Badge>
        )}
        {retryLabel(item) && <Badge variant="outline">{retryLabel(item)}</Badge>}
      </p>
      {client && <p className="text-sm font-medium">{client}</p>}
      {playbackLog && <p className="text-xs text-muted-foreground">{playbackLog}</p>}
      {warningLog && <p className="text-xs text-muted-foreground">{warningLog}</p>}
      {voice && <p className="text-xs text-muted-foreground">{voice}</p>}
      {describeTts(item) && <p className="text-xs text-muted-foreground">{describeTts(item)}</p>}
      <TimingBar latency={item.latency_ms} />
      {item.sources.length > 0 && (
        <ol className="flex flex-wrap gap-2" aria-label="Source frames">
          {item.sources.map((source) => (
            <li key={`${source.rank}-${source.kind}`} className="flex w-44 gap-2 text-xs">
              {source.thumb_url && source.frame_id ? (
                <button
                  type="button"
                  className="shrink-0 overflow-hidden rounded border hover:border-primary"
                  aria-label={`Open source frame ${source.rank}: ${describeSource(source)}`}
                  onClick={() => onSource(source.frame_id as string)}
                >
                  <img src={source.thumb_url} alt="" loading="lazy" className="h-16 w-9 object-cover" />
                </button>
              ) : (
                <span className="flex h-16 w-9 shrink-0 items-center justify-center rounded border text-[0.6rem] text-muted-foreground">
                  {source.kind === 'live' ? 'live' : 'gone'}
                </span>
              )}
              <span className="text-muted-foreground">{describeSource(source)}</span>
            </li>
          ))}
        </ol>
      )}
      <p className="text-xs text-muted-foreground">
        {item.provider}
        {item.model ? ` (${item.model})` : ''}
      </p>
    </li>
  )
}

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

  const newest = items[0]
  return (
    <Card className="min-h-0 gap-3 py-4 xl:h-full" aria-labelledby="questions-title">
      <CardHeader className="px-4">
        <CardTitle className="flex items-center gap-2 text-lg">
          <h2 id="questions-title">Questions</h2>
          <Badge variant="outline">{items.length} shown</Badge>
        </CardTitle>
      </CardHeader>
      <CardContent className="flex min-h-0 flex-1 flex-col gap-3 px-4">
        <form className="flex gap-2" onSubmit={onAsk}>
          <label htmlFor="ask-text" className="visually-hidden">
            Question
          </label>
          <input
            id="ask-text"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="Ask in English, French or Arabic, e.g. What was written on the wall earlier?"
            maxLength={500}
            dir="auto"
            className="h-9 min-w-0 flex-1 rounded-md border bg-background px-3 text-sm"
          />
          <Button type="submit" disabled={asking || !draft.trim()}>
            {asking ? 'Asking…' : 'Ask'}
          </Button>
        </form>
        {error && (
          <p role="alert" className="text-bad">
            {error}
          </p>
        )}
        {/* Screen readers hear each new answer once. */}
        <p className="visually-hidden" aria-live="polite">
          {newest ? `Latest answer: ${newest.answer}` : ''}
        </p>
        {items.length === 0 ? (
          <p className="text-muted-foreground">No questions yet.</p>
        ) : (
          <ol className="max-h-[70vh] min-h-0 flex-1 space-y-3 overflow-y-auto pr-1 xl:max-h-none">
            {items.map((item) => (
              <AnswerCard key={item.question_id} item={item} onSource={setSelected} />
            ))}
          </ol>
        )}
      </CardContent>
      <FrameDetailSheet frameId={selected} refreshKey={0} onClose={() => setSelected(null)} />
    </Card>
  )
}
