import { describe, expect, it } from 'vitest'
import { dropExpired, fetchFrames, frameFromEvent, mergeFrames, type FrameItem } from './frames.ts'

const frame = (id: string, capturedAt: string, expiresAt = '2026-11-10T11:00:00Z'): FrameItem => ({
  id,
  session_id: 's',
  source: 'phone',
  captured_at: capturedAt,
  expires_at: expiresAt,
  width: 1280,
  height: 720,
  faces_blurred: 0,
  image_url: `/api/frames/${id}/image`,
  thumb_url: `/api/frames/${id}/thumb`,
})

describe('frameFromEvent', () => {
  it('builds backend image URLs (never a storage URL) from a frame.stored event', () => {
    const item = frameFromEvent({
      type: 'frame.stored',
      frame_id: 'abc',
      session_id: 's',
      source: 'server',
      captured_at: '2026-11-10T10:00:00Z',
      expires_at: '2026-11-10T10:30:00Z',
      width: 720,
      height: 1280,
      faces_blurred: 2,
    })
    expect(item).toMatchObject({
      id: 'abc',
      source: 'server',
      faces_blurred: 2,
      image_url: '/api/frames/abc/image',
      thumb_url: '/api/frames/abc/thumb',
    })
  })

  it('ignores malformed events', () => {
    expect(frameFromEvent({ type: 'frame.stored', frame_id: 7 })).toBeNull()
    expect(frameFromEvent({ type: 'frame.stored', frame_id: 'a', session_id: 's' })).toBeNull()
  })
})

describe('mergeFrames', () => {
  it('keeps newest first, without duplicates, capped', () => {
    const a = frame('a', '2026-11-10T10:00:00Z')
    const b = frame('b', '2026-11-10T10:00:05Z')
    const c = frame('c', '2026-11-10T10:00:10Z')
    expect(mergeFrames([a], [c, b, a]).map((f) => f.id)).toEqual(['c', 'b', 'a'])
    expect(mergeFrames([b, a], [c], 2).map((f) => f.id)).toEqual(['c', 'b'])
  })
})

describe('dropExpired', () => {
  const now = Date.parse('2026-11-10T10:30:00Z')
  const live = frame('live', '2026-11-10T10:10:00Z', '2026-11-10T10:40:00Z')
  const old = frame('old', '2026-11-10T09:59:00Z', '2026-11-10T10:29:00Z')

  it('removes frames past their retention time and frames the server deleted', () => {
    expect(dropExpired([live, old], now)).toEqual([live])
    expect(dropExpired([live], now, ['live'])).toEqual([])
  })

  it('returns the same array when nothing changed (no re-render)', () => {
    const list = [live]
    expect(dropExpired(list, now)).toBe(list)
  })
})

describe('fetchFrames', () => {
  it('reads the items of GET /api/frames', async () => {
    const items = [frame('a', '2026-11-10T10:00:00Z')]
    let requested = ''
    const fetchImpl = (async (url: RequestInfo | URL) => {
      requested = String(url)
      return Response.json({ items, total: 1, limit: 60, offset: 0 })
    }) as typeof fetch
    expect(await fetchFrames(60, fetchImpl)).toEqual(items)
    expect(requested).toBe('/api/frames?limit=60')
  })

  it('throws on an HTTP error', async () => {
    const fetchImpl = (async () => new Response('', { status: 500 })) as typeof fetch
    await expect(fetchFrames(60, fetchImpl)).rejects.toThrow('500')
  })
})
