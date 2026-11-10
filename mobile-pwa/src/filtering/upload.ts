// POST /api/frames: one kept keyframe (JPEG) plus what the phone measured, as multipart.
// The server re-checks quality, blurs faces and stores only the blurred image.

import { HttpError } from '../streaming/signaling.ts'
import type { Scores } from './quality.ts'

/** What the filter did since the previous successful upload (for the strategy comparison). */
export interface FilterCounters {
  checked: number
  rejected_blur: number
  rejected_brightness: number
  rejected_duplicate: number
  rejected_interval: number
  upload_failed: number
}

export const emptyCounters = (): FilterCounters => ({
  checked: 0,
  rejected_blur: 0,
  rejected_brightness: 0,
  rejected_duplicate: 0,
  rejected_interval: 0,
  upload_failed: 0,
})

export interface UploadResult {
  stored: boolean
  reason: string | null
}

export function frameMetadata(
  sessionId: string,
  capturedAt: Date,
  scores: Scores,
  filterMs: number,
  counters: FilterCounters,
): Record<string, unknown> {
  return {
    session_id: sessionId,
    captured_at: capturedAt.toISOString(),
    blur_score: Math.round(scores.blurScore * 10) / 10,
    brightness: Math.round(scores.brightness * 10) / 10,
    phash: scores.phash,
    filter_ms: Math.round(filterMs * 10) / 10,
    counters,
  }
}

export async function uploadFrame(
  jpeg: Blob,
  metadata: Record<string, unknown>,
  fetchImpl: typeof fetch = fetch,
): Promise<UploadResult> {
  const form = new FormData()
  form.append('image', jpeg, 'frame.jpg')
  form.append('metadata', JSON.stringify(metadata))
  const res = await fetchImpl('/api/frames', { method: 'POST', body: form, headers: { Accept: 'application/json' } })
  if (!res.ok) throw new HttpError(res.status, `Server answered ${res.status}`)
  const body = (await res.json()) as Partial<UploadResult>
  return { stored: body.stored === true, reason: body.reason ?? null }
}
