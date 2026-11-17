// Stored keyframes: client for GET /api/frames plus the pure list helpers the timeline uses.
// Images are loaded from the backend (/api/frames/{id}/thumb), never from object storage
// directly. Every stored image is already face-blurred by the server.

import type { ServerEvent } from '../status/events.ts'

export interface FrameItem {
  id: string
  session_id: string
  captured_at: string
  expires_at: string
  width: number
  height: number
  faces_blurred: number
  image_url: string
  thumb_url: string
  /** Brightened or sharpened before it was stored. */
  enhanced?: boolean
  /** Has text or at least one object (set when the frame is stored, updated when enriched). */
  informative?: boolean
}

export interface FrameText {
  text: string
  confidence: number
  language: string | null
}

export interface FrameObject {
  label: string
  confidence: number
}

/** GET /api/frames/{id}: the frame with the text read in it and its objects. */
export interface FrameDetail extends FrameItem {
  texts: FrameText[]
  objects: FrameObject[]
  has_embedding: boolean
}

export async function fetchFrameDetail(id: string, fetchImpl: typeof fetch = fetch): Promise<FrameDetail> {
  const res = await fetchImpl(`/api/frames/${id}`, { headers: { Accept: 'application/json' } })
  if (res.status === 404) throw new Error('This frame is no longer stored.')
  if (!res.ok) throw new Error(`Server answered ${res.status}`)
  const body = (await res.json()) as Partial<FrameDetail>
  return { ...(body as FrameDetail), texts: body.texts ?? [], objects: body.objects ?? [] }
}

/** "chair x2, person" — labels with how often each was found, most frequent first. */
export function summariseObjects(objects: readonly FrameObject[]): string[] {
  const counts = new Map<string, number>()
  for (const found of objects) counts.set(found.label, (counts.get(found.label) ?? 0) + 1)
  return [...counts.entries()]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .map(([label, count]) => (count > 1 ? `${label} ×${count}` : label))
}

/** Mark a frame in the list as informative (from a `frame.enriched` event). */
export function markEnriched(current: FrameItem[], frameId: string, informative: boolean): FrameItem[] {
  return current.map((frame) => (frame.id === frameId ? { ...frame, informative } : frame))
}

export const MAX_TIMELINE_FRAMES = 60

export async function fetchFrames(limit = MAX_TIMELINE_FRAMES, fetchImpl: typeof fetch = fetch): Promise<FrameItem[]> {
  const res = await fetchImpl(`/api/frames?limit=${limit}`, { headers: { Accept: 'application/json' } })
  if (!res.ok) throw new Error(`Server answered ${res.status}`)
  const body = (await res.json()) as { items?: FrameItem[] }
  return body.items ?? []
}

/** Build a timeline item from a `frame.stored` event; null if the event is malformed. */
export function frameFromEvent(event: ServerEvent): FrameItem | null {
  const { frame_id, session_id, captured_at, expires_at, width, height, faces_blurred, enhanced, objects } =
    event
  if (
    typeof frame_id !== 'string' ||
    typeof session_id !== 'string' ||
    typeof captured_at !== 'string' ||
    typeof expires_at !== 'string'
  ) {
    return null
  }
  return {
    id: frame_id,
    session_id,
    captured_at,
    expires_at,
    width: typeof width === 'number' ? width : 0,
    height: typeof height === 'number' ? height : 0,
    faces_blurred: typeof faces_blurred === 'number' ? faces_blurred : 0,
    enhanced: enhanced === true,
    informative: Array.isArray(objects) && objects.length > 0,
    image_url: `/api/frames/${frame_id}/image`,
    thumb_url: `/api/frames/${frame_id}/thumb`,
  }
}

/** Add frames (no duplicates), newest first, capped. */
export function mergeFrames(current: FrameItem[], incoming: FrameItem[], max = MAX_TIMELINE_FRAMES): FrameItem[] {
  const byId = new Map<string, FrameItem>()
  for (const frame of [...incoming, ...current]) if (!byId.has(frame.id)) byId.set(frame.id, frame)
  return [...byId.values()].sort((a, b) => b.captured_at.localeCompare(a.captured_at)).slice(0, max)
}

/** Remove frames whose retention time has passed or that the server reported as deleted. */
export function dropExpired(current: FrameItem[], nowMs: number, deletedIds: readonly string[] = []): FrameItem[] {
  const deleted = new Set(deletedIds)
  const kept = current.filter((f) => !deleted.has(f.id) && Date.parse(f.expires_at) > nowMs)
  return kept.length === current.length ? current : kept
}
