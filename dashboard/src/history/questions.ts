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
  /** none: a voice question that was not understood (nothing routed, no model call) */
  intent: 'now' | 'past' | 'repeat' | 'none'
  route_keyword: string | null
  answer: string
  uncertain: boolean
  /** ok | no_live_frame | no_evidence | rate_limited | daily_limit | provider_error | not_understood | repeated | nothing_to_repeat */
  status: string
  provider: string
  model: string | null
  safety_rewritten: boolean
  asked_at: string
  sources: AnswerSource[]
  latency_ms: Record<string, number>
  input?: 'text' | 'voice'
  /** Voice: Whisper model, language (given or detected), confidence, audio length. */
  stt?: { model?: string; language?: string; language_given?: boolean; language_probability?: number | null; avg_logprob?: number | null; audio_s?: number } | null
  /** Requests sent to Gemini for this answer: 2 means it was retried once after a 503. */
  provider_requests?: number
  /** The phone's own timings, from releasing the button to hearing the answer. */
  client_latency_ms?: ClientLog | null
  /** 0.9.1: spoken by ElevenLabs or by the phone's own voice; credits and MP3 size. */
  voice?: 'elevenlabs' | 'device'
  voice_note?: string | null
  tts_credits?: number | null
  tts_bytes?: number | null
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

const STEP_ORDER = ['upload_read', 'checks', 'stt_decode', 'stt', 'language', 'route', 'embed', 'search', 'frames', 'quota', 'model', 'retry_wait', 'model_retry', 'safety', 'tts', 'store']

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
    case 'not_understood':
      return 'not understood'
    case 'repeated':
      return 'repeated the last answer'
    case 'nothing_to_repeat':
      return 'nothing to repeat'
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

/** "voice · Whisper base · en detected (0.99) · 2.4 s of audio" */
export function describeVoice(item: AnswerItem): string | null {
  if (item.input !== 'voice' || !item.stt) return null
  const stt = item.stt
  const lang = stt.language
    ? `${stt.language} ${stt.language_given ? 'given' : `detected${stt.language_probability ? ` (${stt.language_probability.toFixed(2)})` : ''}`}`
    : ''
  const audio = stt.audio_s === undefined ? '' : ` · ${stt.audio_s.toFixed(1)} s of audio`
  return `voice · Whisper ${stt.model ?? '?'} · ${lang}${audio}`
}

/** The phone's timings and (0.13.4) its playback log. */
export interface ClientLog {
  stop_to_file_ms?: number
  upload_ms?: number
  response_to_speech_ms?: number
  speech_ms?: number
  stop_to_speech_ms?: number
  audio_bytes?: number
  speech_end?: string
  audio_s?: number
  audio_position_s?: number
  ios_paused?: boolean
  warnings?: { text: string; outcome: string; ago_s: number }[]
}

/** "phone playback: played 6.4 of 8.9 s (player), 6.5 s by the clock · stopped: ios-ended · iOS paused it" */
export function describePlayback(log: ClientLog | null | undefined): string | null {
  if (!log || log.speech_end === undefined) return null
  const s = (v: number) => v.toFixed(1)
  const parts: string[] = []
  if (log.audio_position_s !== undefined && log.audio_s !== undefined) {
    parts.push(`played ${s(log.audio_position_s)} of ${s(log.audio_s)} s`)
  } else if (log.speech_ms !== undefined) {
    parts.push(`spoke ${s(log.speech_ms / 1000)} s`)
  }
  parts.push(`stopped: ${log.speech_end}`)
  if (log.ios_paused) parts.push('iOS paused it')
  return `phone playback: ${parts.join(' · ')}`
}

/** "phone warnings: Door ahead. spoken (12.3 s before) · Chair ahead. dropped-extra (…)" */
export function describeWarnings(log: ClientLog | null | undefined): string | null {
  if (!log?.warnings?.length) return null
  return `phone warnings: ${log.warnings.map((w) => `${w.text} ${w.outcome} (${w.ago_s.toFixed(1)} s before)`).join(' · ')}`
}

/** "phone: answer heard 3.4 s after the question ended (round trip 2.9 s)" */
export function describeClient(latency: ClientLog | null | undefined): string | null {
  if (!latency || latency.stop_to_speech_ms === undefined) return null
  const round = latency.upload_ms === undefined ? '' : ` (round trip ${(latency.upload_ms / 1000).toFixed(1)} s)`
  return `phone: answer heard ${(latency.stop_to_speech_ms / 1000).toFixed(1)} s after the question ended${round}`
}

/** "retried after 503" when Gemini needed its one extra request, else null. */
export function retryLabel(item: Pick<AnswerItem, 'provider_requests'>): string | null {
  return (item.provider_requests ?? 0) >= 2 ? 'retried after 503' : null
}

/** "ElevenLabs voice · 12 credits · 7 kB", or null for the phone's own voice. */
export function describeTts(item: Pick<AnswerItem, 'voice' | 'tts_credits' | 'tts_bytes'>): string | null {
  if (item.voice !== 'elevenlabs') return null
  const parts = ['ElevenLabs voice']
  if (item.tts_credits != null) parts.push(`${item.tts_credits} credits`)
  if (item.tts_bytes != null) parts.push(`${(item.tts_bytes / 1024).toFixed(0)} kB`)
  return parts.join(' · ')
}

export interface TimingSegment {
  step: string
  ms: number
  /** Share of the steps' sum, 0–100. */
  percent: number
}

/** The answer's steps in pipeline order, for the stacked timing bar (steps under 1 ms left out). */
export function timingSegments(latency: Record<string, number>): TimingSegment[] {
  const steps = Object.entries(latency)
    .filter(([step, ms]) => step !== 'total' && ms >= 1)
    .sort(([a], [b]) => {
      const ia = STEP_ORDER.indexOf(a)
      const ib = STEP_ORDER.indexOf(b)
      return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib)
    })
  const sum = steps.reduce((total, [, ms]) => total + ms, 0)
  return steps.map(([step, ms]) => ({ step, ms: Math.round(ms), percent: sum > 0 ? (100 * ms) / sum : 0 }))
}
