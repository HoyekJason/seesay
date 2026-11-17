import { describe, expect, it } from 'vitest'
import {
  dropExpired,
  fetchFrameDetail,
  fetchFrames,
  frameFromEvent,
  markEnriched,
  mergeFrames,
  summariseObjects,
  type FrameItem,
} from './frames.ts'

const frame = (id: string, capturedAt: string, expiresAt = '2026-11-10T11:00:00Z'): FrameItem => ({
  id,
  session_id: 's',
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
      captured_at: '2026-11-10T10:00:00Z',
      expires_at: '2026-11-10T10:30:00Z',
      width: 720,
      height: 1280,
      faces_blurred: 2,
    })
    expect(item).toMatchObject({
      id: 'abc',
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

describe('frame details', () => {
  it('summarises object labels with counts, most frequent first', () => {
    const objects = [
      { label: 'person', confidence: 0.9 },
      { label: 'chair', confidence: 0.8 },
      { label: 'chair', confidence: 0.6 },
      { label: 'tv', confidence: 0.5 },
    ]
    expect(summariseObjects(objects)).toEqual(['chair ×2', 'person', 'tv'])
    expect(summariseObjects([])).toEqual([])
  })

  it('marks one frame as informative when it is enriched', () => {
    const list = [frame('a', '2026-11-10T10:00:00Z'), frame('b', '2026-11-10T10:00:05Z')]
    const next = markEnriched(list, 'b', true)
    expect(next.map((f) => f.informative)).toEqual([undefined, true])
    expect(list[1]?.informative).toBeUndefined() // the old list is not modified
  })

  it('loads the texts and objects of a frame, and explains a frame that is gone', async () => {
    const detail = {
      ...frame('a', '2026-11-10T10:00:00Z'),
      texts: [{ text: 'Sortie', confidence: 0.9, language: null }],
      objects: [{ label: 'door', confidence: 0.7 }],
      has_embedding: true,
    }
    let requested = ''
    const ok = (async (url: RequestInfo | URL) => {
      requested = String(url)
      return Response.json(detail)
    }) as typeof fetch
    expect(await fetchFrameDetail('a', ok)).toEqual(detail)
    expect(requested).toBe('/api/frames/a')
    const gone = (async () => new Response('', { status: 404 })) as typeof fetch
    await expect(fetchFrameDetail('a', gone)).rejects.toThrow('no longer stored')
  })

  it('takes enhanced and the object labels from the stored event', () => {
    const item = frameFromEvent({
      type: 'frame.stored',
      frame_id: 'abc',
      session_id: 's',
      captured_at: '2026-11-10T10:00:00Z',
      expires_at: '2026-11-10T10:30:00Z',
      enhanced: true,
      objects: ['chair'],
    })
    expect(item).toMatchObject({ enhanced: true, informative: true })
  })
})
