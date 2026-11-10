// KeyframeSampler (strategies `hybrid` / `hybrid_ai`): every `keyframe_check_interval_ms` it grabs
// the current camera frame, lets the Web Worker judge it, and uploads the frames worth keeping.
//
// Back-pressure: one frame at a time. While the worker is busy or an upload is in flight, ticks
// are skipped, so a slow network can never build a backlog of stale frames. A 413 (frame larger
// than the server's limit) or 503 (server busy) just drops that frame.
//
// Independent of the WebRTC stream: if uploads fail, the live video keeps going.

import type { Thresholds } from '../api/system.ts'
import { HttpError } from '../streaming/signaling.ts'
import { emptyCounters, frameMetadata, uploadFrame, type FilterCounters } from './upload.ts'
import type { WorkerRequest, WorkerResponse } from './worker.ts'

export interface KeyframeStats {
  checked: number
  uploaded: number
  stored: number
  lastError: string | null
}

export class KeyframeSampler {
  private worker: Worker | null = null
  private timer: ReturnType<typeof setInterval> | undefined
  private busy = false
  private counters: FilterCounters = emptyCounters()
  private stats: KeyframeStats = { checked: 0, uploaded: 0, stored: 0, lastError: null }
  private capturedAt = new Date()
  private readonly video: HTMLVideoElement
  private readonly sessionId: string
  private readonly thresholds: Thresholds
  private readonly maxUploadBytes: number
  private readonly onStats: (stats: KeyframeStats) => void

  constructor(
    video: HTMLVideoElement,
    sessionId: string,
    thresholds: Thresholds,
    maxUploadBytes: number,
    onStats: (stats: KeyframeStats) => void,
  ) {
    this.video = video
    this.sessionId = sessionId
    this.thresholds = thresholds
    this.maxUploadBytes = maxUploadBytes
    this.onStats = onStats
  }

  start(): void {
    if (this.worker) return
    this.worker = new Worker(new URL('./worker.ts', import.meta.url), { type: 'module' })
    this.worker.onmessage = (event: MessageEvent<WorkerResponse>) => void this.onResult(event.data)
    this.worker.onerror = (event) => this.fail(event.message || 'filter worker failed')
    this.post({ type: 'init', thresholds: this.thresholds })
    this.timer = setInterval(() => void this.tick(), this.thresholds.keyframe_check_interval_ms)
  }

  stop(): void {
    clearInterval(this.timer)
    this.timer = undefined
    this.worker?.terminate()
    this.worker = null
    this.busy = false
  }

  private post(message: WorkerRequest, transfer: Transferable[] = []): void {
    this.worker?.postMessage(message, transfer)
  }

  private async tick(): Promise<void> {
    // HAVE_CURRENT_DATA (2): the video element has a frame to grab.
    if (this.busy || !this.worker || this.video.readyState < 2 || this.video.videoWidth === 0) return
    this.busy = true
    try {
      this.capturedAt = new Date()
      const bitmap = await createImageBitmap(this.video)
      if (!this.worker) return bitmap.close()
      this.post({ type: 'frame', bitmap, nowMs: performance.now() }, [bitmap])
    } catch (err) {
      this.fail(err instanceof Error ? err.message : String(err))
    }
  }

  private async onResult(result: WorkerResponse): Promise<void> {
    try {
      if (result.type === 'error') return this.fail(result.message)
      this.counters.checked += 1
      this.stats.checked += 1
      if (result.type === 'rejected') {
        this.counters[`rejected_${result.reason}`] += 1
        return
      }
      if (result.jpeg.size > this.maxUploadBytes) {
        this.counters.upload_failed += 1
        this.stats.lastError = 'frame larger than the upload limit'
        return
      }
      const metadata = frameMetadata(this.sessionId, this.capturedAt, result.scores, result.filterMs, this.counters)
      try {
        const outcome = await uploadFrame(result.jpeg, metadata)
        this.counters = emptyCounters() // reported: start counting again
        this.stats.uploaded += 1
        if (outcome.stored) this.stats.stored += 1
        this.stats.lastError = null
      } catch (err) {
        this.counters.upload_failed += 1
        this.stats.lastError =
          err instanceof HttpError && err.status === 503
            ? 'server busy'
            : err instanceof Error
              ? err.message
              : String(err)
      }
    } finally {
      this.busy = false
      this.onStats({ ...this.stats })
    }
  }

  private fail(message: string): void {
    this.busy = false
    this.stats.lastError = message
    this.onStats({ ...this.stats })
  }
}
