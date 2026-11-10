/// <reference lib="webworker" />
// Web Worker: keeps the quality filter and the JPEG encoding off the main thread, so the camera
// preview and the WebRTC stream stay smooth.
//
// For each frame (an ImageBitmap transferred from the page):
//   1. draw it at 640 px (long side) and measure blur / brightness / perceptual hash
//   2. decide (decision.ts)
//   3. only if kept: encode the FULL-resolution frame as JPEG and send it back for upload

import type { Thresholds } from '../api/system.ts'
import { KeyframeFilter, type RejectReason } from './decision.ts'
import { measure, qualitySize, type Scores } from './quality.ts'

export type WorkerRequest =
  | { type: 'init'; thresholds: Thresholds }
  | { type: 'frame'; bitmap: ImageBitmap; nowMs: number }

export type WorkerResponse =
  | { type: 'rejected'; reason: RejectReason; filterMs: number }
  | { type: 'kept'; jpeg: Blob; width: number; height: number; scores: Scores; filterMs: number }
  | { type: 'error'; message: string }

let thresholds: Thresholds | null = null
let filter: KeyframeFilter | null = null
let small: OffscreenCanvas | null = null
let full: OffscreenCanvas | null = null

function canvas(existing: OffscreenCanvas | null, width: number, height: number): OffscreenCanvas {
  if (existing && existing.width === width && existing.height === height) return existing
  return new OffscreenCanvas(width, height)
}

async function handleFrame(bitmap: ImageBitmap, nowMs: number): Promise<WorkerResponse> {
  if (!thresholds || !filter) return { type: 'error', message: 'worker not initialised' }
  const started = performance.now()
  if (filter.tooSoon(nowMs)) return { type: 'rejected', reason: 'interval', filterMs: 0 }

  const size = qualitySize(bitmap.width, bitmap.height, thresholds.quality_resize_px)
  small = canvas(small, size.width, size.height)
  const ctx = small.getContext('2d', { willReadFrequently: true })
  if (!ctx) return { type: 'error', message: 'no 2d context in worker' }
  ctx.drawImage(bitmap, 0, 0, size.width, size.height)
  const scores = measure(ctx.getImageData(0, 0, size.width, size.height).data, size.width, size.height)

  const decision = filter.decide(scores, nowMs)
  if (!decision.keep) return { type: 'rejected', reason: decision.reason, filterMs: performance.now() - started }

  full = canvas(full, bitmap.width, bitmap.height)
  const fullCtx = full.getContext('2d')
  if (!fullCtx) return { type: 'error', message: 'no 2d context in worker' }
  fullCtx.drawImage(bitmap, 0, 0)
  const jpeg = await full.convertToBlob({ type: 'image/jpeg', quality: thresholds.keyframe_jpeg_quality })
  return {
    type: 'kept',
    jpeg,
    width: bitmap.width,
    height: bitmap.height,
    scores,
    filterMs: performance.now() - started,
  }
}

self.onmessage = (event: MessageEvent<WorkerRequest>) => {
  const message = event.data
  if (message.type === 'init') {
    thresholds = message.thresholds
    filter = new KeyframeFilter(message.thresholds)
    return
  }
  const { bitmap, nowMs } = message
  handleFrame(bitmap, nowMs)
    .catch((err: unknown): WorkerResponse => ({ type: 'error', message: err instanceof Error ? err.message : String(err) }))
    .then((response) => {
      bitmap.close()
      self.postMessage(response)
    })
}
