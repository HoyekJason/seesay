import { describe, expect, it } from 'vitest'
import { voiceUsage } from '../api/system.ts'
import {
  askQuestion,
  describeClient,
  describePlayback,
  describeWarnings,
  describeLatency,
  describeSource,
  describeVoice,
  fetchHistory,
  mergeAnswers,
  retryLabel,
  statusLabel,
  timingSegments,
  describeTts,
  type AnswerItem,
  type AnswerSource,
} from './questions.ts'

const item = (id: string, askedAt: string, answer = 'A door.'): AnswerItem => ({
  question_id: id,
  answer_id: `a-${id}`,
  question: 'What is in front of me?',
  language: 'en',
  intent: 'now',
  route_keyword: null,
  answer,
  uncertain: false,
  status: 'ok',
  provider: 'mock',
  model: 'mock-1',
  safety_rewritten: false,
  asked_at: askedAt,
  sources: [],
  latency_ms: { total: 10 },
})

const stored = (overrides: Partial<AnswerSource> = {}): AnswerSource => ({
  kind: 'stored',
  frame_id: 'f1',
  captured_at: '2026-11-17T10:00:00Z',
  age_s: 125,
  rank: 1,
  score: 0.574,
  score_parts: { text: 1, vector: 0, recency: 0.871, total: 0.574, cosine: null },
  thumb_url: '/api/frames/f1/thumb',
  ...overrides,
})

describe('mergeAnswers', () => {
  it('keeps one entry per question, newest first', () => {
    const merged = mergeAnswers(
      [item('1', '2026-11-17T10:00:00Z', 'old')],
      [item('2', '2026-11-17T10:05:00Z'), item('1', '2026-11-17T10:00:00Z', 'new')],
    )
    expect(merged.map((i) => [i.question_id, i.answer])).toEqual([
      ['2', 'A door.'],
      ['1', 'new'],
    ])
  })
})

describe('describeLatency', () => {
  it('lists the steps that took time in pipeline order, then the total', () => {
    expect(describeLatency({ total: 905.4, model: 812.2, search: 14.1, route: 0.01, language: 0.2, safety: 1.3 })).toBe(
      'search 14 · model 812 · safety 1 = 905 ms',
    )
  })
})

describe('describeSource', () => {
  it('explains why a stored frame ranked', () => {
    expect(describeSource(stored())).toBe('#1 · 0.57 (text 1.00, meaning 0.00, recent 0.87) · 2 min ago')
  })

  it('says when the frame has expired and when it was the live picture', () => {
    expect(describeSource(stored({ frame_id: null, thumb_url: null }))).toMatch(/expired$/)
    expect(
      describeSource(stored({ kind: 'live', frame_id: null, score: null, score_parts: null, age_s: 0.4 })),
    ).toBe('live picture (not stored) · 0 s ago')
  })
})

describe('statusLabel', () => {
  it('names refusals and errors, nothing for a normal answer', () => {
    expect(statusLabel('ok')).toBeNull()
    expect(statusLabel('rate_limited')).toBe('refused: per-minute limit')
    expect(statusLabel('daily_limit')).toBe('refused: daily limit')
    expect(statusLabel('repeated')).toBe('repeated the last answer')
    expect(statusLabel('nothing_to_repeat')).toBe('nothing to repeat')
  })
})

describe('API client', () => {
  it('loads the history', async () => {
    const fetchImpl = (async (url: string) => {
      expect(url).toBe('/api/questions/history?limit=20')
      return new Response(JSON.stringify({ items: [item('1', '2026-11-17T10:00:00Z')] }))
    }) as typeof fetch
    expect((await fetchHistory(20, fetchImpl)).length).toBe(1)
  })

  it('posts a text question and reports the server message on an error', async () => {
    const ok = (async (_url: string, init?: RequestInit) => {
      expect(JSON.parse(String(init?.body))).toEqual({ text: 'What is in front of me?' })
      return new Response(JSON.stringify(item('9', '2026-11-17T10:00:00Z')))
    }) as typeof fetch
    expect((await askQuestion('What is in front of me?', ok)).question_id).toBe('9')
    const tooLong = (async () =>
      new Response(JSON.stringify({ detail: 'The question is longer than 500 characters' }), {
        status: 422,
      })) as typeof fetch
    await expect(askQuestion('x', tooLong)).rejects.toThrow('longer than 500')
  })
})

describe('voice questions', () => {
  it('describes what Whisper heard and the phone timings', () => {
    const voice = {
      ...item('v', '2026-11-17T10:00:00Z'),
      input: 'voice' as const,
      stt: { model: 'base', language: 'fr', language_given: false, language_probability: 0.991, audio_s: 2.44 },
    }
    expect(describeVoice(voice)).toBe('voice · Whisper base · fr detected (0.99) · 2.4 s of audio')
    expect(describeVoice(item('t', '2026-11-17T10:00:00Z'))).toBeNull()
    expect(describeClient({ stop_to_speech_ms: 3420, upload_ms: 2910 })).toBe(
      'phone: answer heard 3.4 s after the question ended (round trip 2.9 s)',
    )
    expect(describeClient(null)).toBeNull()
  })
})

describe('retryLabel', () => {
  it('marks an answer that needed the one retry after a 503', () => {
    expect(retryLabel({ provider_requests: 2 })).toBe('retried after 503')
    expect(retryLabel({ provider_requests: 1 })).toBeNull()
    expect(retryLabel({})).toBeNull()
  })
})

describe('timingSegments', () => {
  it('orders the steps like the pipeline, drops tiny ones and gives each its share', () => {
    const segments = timingSegments({ model: 750, stt: 200, route: 0.2, frames: 50, total: 1010 })
    expect(segments.map((s) => s.step)).toEqual(['stt', 'frames', 'model'])
    expect(segments.map((s) => Math.round(s.percent))).toEqual([20, 5, 75])
  })

  it('puts the 503 retry after the first model call', () => {
    const segments = timingSegments({ model_retry: 900, retry_wait: 500, model: 300 })
    expect(segments.map((s) => s.step)).toEqual(['model', 'retry_wait', 'model_retry'])
  })
})

describe('ElevenLabs voice (0.9.1)', () => {
  it('says how the answer was spoken', () => {
    expect(describeTts({ voice: 'elevenlabs', tts_credits: 12, tts_bytes: 7168 })).toBe('ElevenLabs voice · 12 credits · 7 kB')
    expect(describeTts({ voice: 'device' })).toBeNull()
  })

  it('shows ElevenLabs characters today against the limit, only when the server has a key', () => {
    expect(voiceUsage({ voice_provider: 'elevenlabs', elevenlabs_chars_today: 120, elevenlabs_daily_char_limit: 3000 })).toBe('120 / 3000 chars')
    expect(voiceUsage({ voice_provider: 'device', elevenlabs_chars_today: 0, elevenlabs_daily_char_limit: 3000 })).toBeNull()
  })

  it('puts the voice step after the safety filter', () => {
    expect(timingSegments({ store: 5, tts: 700, safety: 2, model: 900 }).map((s) => s.step)).toEqual(['model', 'safety', 'tts', 'store'])
  })
})

describe('phone playback log (0.13.4)', () => {
  it('describes a cut answer and the warnings', () => {
    const log = {
      speech_ms: 6500,
      speech_end: 'ios-ended',
      audio_s: 8.9,
      audio_position_s: 6.4,
      ios_paused: true,
      warnings: [{ text: 'Door ahead.', outcome: 'dropped-extra', ago_s: 12.3 }],
    }
    expect(describePlayback(log)).toBe('phone playback: played 6.4 of 8.9 s · stopped: ios-ended · iOS paused it')
    expect(describeWarnings(log)).toBe('phone warnings: Door ahead. dropped-extra (12.3 s before)')
    expect(describePlayback({ stop_to_speech_ms: 3000 })).toBeNull()
    expect(describeWarnings({})).toBeNull()
  })
})
