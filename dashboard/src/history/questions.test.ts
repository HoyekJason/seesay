import { describe, expect, it } from 'vitest'
import {
  askQuestion,
  describeLatency,
  describeSource,
  fetchHistory,
  mergeAnswers,
  statusLabel,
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
