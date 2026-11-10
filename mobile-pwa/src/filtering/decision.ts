// Keyframe decision: which checked frames are worth uploading. Every threshold comes from the
// server (GET /api/system/config) — nothing is hard-coded on the phone.
//
// Order: too soon after the last kept frame -> too dark / too bright -> blurry -> near-duplicate
// of the last kept frame (perceptual-hash distance below the minimum).

import type { Thresholds } from '../api/system.ts'
import { hammingDistance, type Scores } from './quality.ts'

export type RejectReason = 'interval' | 'brightness' | 'blur' | 'duplicate'

export type Decision = { keep: true } | { keep: false; reason: RejectReason }

export class KeyframeFilter {
  private lastKeptAt: number | null = null
  private lastKeptHash: string | null = null
  private readonly thresholds: Thresholds

  constructor(thresholds: Thresholds) {
    this.thresholds = thresholds
  }

  /** Cheap check before any pixel work: is it too soon after the last kept frame? */
  tooSoon(nowMs: number): boolean {
    return this.lastKeptAt !== null && nowMs - this.lastKeptAt < this.thresholds.keyframe_min_interval_ms
  }

  decide(scores: Scores, nowMs: number): Decision {
    const t = this.thresholds
    if (this.tooSoon(nowMs)) return { keep: false, reason: 'interval' }
    if (scores.brightness < t.brightness_min || scores.brightness > t.brightness_max) {
      return { keep: false, reason: 'brightness' }
    }
    if (scores.blurScore <= t.blur_min_laplacian_var) return { keep: false, reason: 'blur' }
    if (
      this.lastKeptHash !== null &&
      hammingDistance(scores.phash, this.lastKeptHash) < t.phash_min_hamming_distance
    ) {
      return { keep: false, reason: 'duplicate' }
    }
    this.lastKeptAt = nowMs
    this.lastKeptHash = scores.phash
    return { keep: true }
  }
}
