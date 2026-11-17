// Questions and answers: client for POST /api/questions and GET /api/questions/history, plus
// the pure helpers the history panel uses. Source thumbnails come from the backend
// (/api/frames/{id}/thumb, always face-blurred); a source whose frame has expired has none.

export interface ScoreParts {
  text: number
  vector: number
  recency: number
  total: number
  cosine: number | null
}

export interface AnswerSource {
  kind: 'stored' | 'live'
  /** null: the live picture (never stored), or the frame has expired since. */
  frame_id: string | null
  captured_at: string | null
  age_s: number | null
  rank: number
  score: number | null
  score_parts: ScoreParts | null
  thumb_url: string | null
}

export interface AnswerItem {
  question_id: string
  answer_id: string
  question: string
  language: string
  intent: 'now' | 'past'
  route_keyword: string | null
  answer: string
  uncertain: boolean
  /** ok | no_live_frame | no_evidence | rate_limited | daily_limit | provider_error */
  status: string
  provider: string
  model: string | null
  safety_rewritten: boolean
  asked_at: string
  sources: AnswerSource[]
  latency_ms: Record<string, number>
}

export async function fetchHistory(limit = 20, fetchImpl: typeof fetch = fetch): Promise<AnswerItem[]> {
  const res = await fetchImpl(`/api/questions/history?limit=${limit}`, { headers: { Accept: 'application/json' } })
  if (!res.ok) throw new Error(`Server answered ${res.status}`)
  const body = (await res.json()) as { items?: AnswerItem[] }
  return body.items ?? []
}

export async function askQuestion(text: string, fetchImpl: typeof fetch = fetch): Promise<AnswerItem> {
  const res = await fetchImpl('/api/questions', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({ text }),
  })
  if (!res.ok) {
    const detail = await res.json().catch(() => null)
    const message = detail && typeof detail.detail === 'string' ? detail.detail : `Server answered ${res.status}`
    throw new Error(message)
  }
  return (await res.json()) as AnswerItem
}

/** Newest first, one entry per question (a fresh answer replaces an older copy). */
export function mergeAnswers(current: AnswerItem[], incoming: AnswerItem[]): AnswerItem[] {
  const byId = new Map(current.map((item) => [item.question_id, item]))
  for (const item of incoming) byId.set(item.question_id, item)
  return [...byId.values()].sort((a, b) => b.asked_at.localeCompare(a.asked_at))
}

const STEP_ORDER = ['stt', 'language', 'route', 'embed', 'search', 'frames', 'quota', 'model', 'safety', 'store']

/** "model 812 · search 14 · … = 905 ms": the steps that took time, in pipeline order. */
export function describeLatency(latency: Record<string, number>): string {
  const steps = Object.keys(latency)
    .filter((step) => step !== 'total')
    .sort((a, b) => {
      const ia = STEP_ORDER.indexOf(a)
      const ib = STEP_ORDER.indexOf(b)
      return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib)
    })
    .filter((step) => (latency[step] ?? 0) >= 1)
    .map((step) => `${step} ${Math.round(latency[step] ?? 0)}`)
  const total = latency.total === undefined ? '' : ` = ${Math.round(latency.total)} ms`
  return steps.join(' · ') + total
}

/** Plain words for a status that is not a normal answer. */
export function statusLabel(status: string): string | null {
  switch (status) {
    case 'ok':
      return null
    case 'no_live_frame':
      return 'no recent live picture'
    case 'no_evidence':
      return 'nothing matching was seen'
    case 'rate_limited':
      return 'refused: per-minute limit'
    case 'daily_limit':
      return 'refused: daily limit'
    case 'provider_error':
      return 'model error'
    default:
      return status
  }
}

/** "#1 · 0.57 (text 1.00, meaning 0.00, recent 0.87) · 2 min ago" */
export function describeSource(source: AnswerSource): string {
  const when = source.age_s === null ? '' : ` · ${formatAge(source.age_s)}`
  if (source.kind === 'live') return `live picture (not stored)${when}`
  const parts = source.score_parts
  const why = parts
    ? ` (text ${parts.text.toFixed(2)}, meaning ${parts.vector.toFixed(2)}, recent ${parts.recency.toFixed(2)})`
    : ''
  const score = source.score === null ? '' : ` · ${source.score.toFixed(2)}${why}`
  const gone = source.frame_id === null ? ' · expired' : ''
  return `#${source.rank}${score}${when}${gone}`
}

export function formatAge(seconds: number): string {
  if (seconds < 60) return `${Math.round(seconds)} s ago`
  return `${Math.round(seconds / 60)} min ago`
}
