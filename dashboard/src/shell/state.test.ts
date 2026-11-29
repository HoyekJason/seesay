import { describe, expect, it } from 'vitest'
import { geminiUsage } from '../api/system.ts'
import type { StreamSnapshot } from '../status/events.ts'
import { nextExpiryS } from '../timeline/useFrames.ts'
import { formatDuration, pageFromHash, privacyState, streamState } from './state.ts'

const live = (extra: Partial<StreamSnapshot> = {}): StreamSnapshot => ({
  live: true,
  session_id: 's',
  publisher_state: 'live',
  fps: 1.94,
  width: 720,
  height: 1280,
  frames_total: 10,
  viewers: 1,
  ...extra,
})

describe('header states', () => {
  it('names the stream state in words', () => {
    expect(streamState(null, false)).toEqual({ text: 'Server offline', tone: 'bad' })
    expect(streamState(null, true)).toEqual({ text: 'No phone', tone: 'idle' })
    expect(streamState(live({ stalled: true }), true)).toEqual({ text: 'Stalled', tone: 'warn' })
    expect(streamState(live(), true)).toEqual({ text: 'Phone live 1.9 fps', tone: 'ok' })
  })

  it('names the privacy filter state, red only when pictures are withheld', () => {
    expect(privacyState(null).tone).toBe('idle')
    expect(privacyState(live({ privacy_filter: 'ok' }))).toEqual({ text: 'Privacy filter on', tone: 'ok' })
    expect(privacyState(live({ privacy_filter: 'unavailable' }))).toEqual({
      text: 'Privacy filter unavailable',
      tone: 'bad',
    })
  })

  it('shows Gemini requests against the daily limit', () => {
    expect(geminiUsage({ gemini_requests_today: 37, gemini_daily_limit: 500 })).toBe('37 / 500')
    expect(geminiUsage({ gemini_requests_today: null, gemini_daily_limit: 500 })).toBeNull()
    expect(geminiUsage(null)).toBeNull()
  })

  it('reads the page from the URL hash', () => {
    expect(pageFromHash('')).toBe('control')
    expect(pageFromHash('#/')).toBe('control')
    expect(pageFromHash('#/evaluation')).toBe('evaluation')
    expect(pageFromHash('#evaluation')).toBe('evaluation')
  })
})

describe('privacy panel', () => {
  it('counts down to the next frame deletion', () => {
    const now = Date.parse('2026-11-29T10:00:00Z')
    const frames = [{ expires_at: '2026-11-29T10:04:05Z' }, { expires_at: '2026-11-29T10:01:30Z' }]
    expect(nextExpiryS(frames, now)).toBe(90)
    expect(nextExpiryS([], now)).toBeNull()
    expect(nextExpiryS([{ expires_at: '2026-11-29T09:59:00Z' }], now)).toBe(0)
  })

  it('formats durations', () => {
    expect(formatDuration(35)).toBe('35 s')
    expect(formatDuration(245)).toBe('4 min 05 s')
  })
})
