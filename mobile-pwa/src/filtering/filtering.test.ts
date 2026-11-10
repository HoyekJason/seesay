import { describe, expect, it, vi } from 'vitest'
import type { Thresholds } from '../api/system.ts'
import { KeyframeFilter } from './decision.ts'
import {
  hammingDistance,
  laplacianVariance,
  meanBrightness,
  measure,
  perceptualHash,
  qualitySize,
  toGray,
} from './quality.ts'
import { emptyCounters, frameMetadata, uploadFrame } from './upload.ts'

const thresholds: Thresholds = {
  quality_resize_px: 640,
  blur_min_laplacian_var: 100,
  brightness_min: 40,
  brightness_max: 220,
  clahe_below_brightness: 60,
  phash_min_hamming_distance: 10,
  keyframe_max_per_second: 2,
  keyframe_min_interval_ms: 500,
  keyframe_check_interval_ms: 250,
  keyframe_jpeg_quality: 0.85,
  ocr_keep_confidence: 0.4,
  ocr_uncertain_below: 0.6,
  retrieval_top_k: 5,
}

const W = 640
const H = 360

/** Deterministic pseudo-random blocks (sharp edges, mid brightness). */
function blocks(seed: number, block = 16, low = 40, high = 215): Uint8Array {
  const gray = new Uint8Array(W * H)
  const value = (bx: number, by: number) => {
    let x = (bx * 73856093) ^ (by * 19349663) ^ (seed * 83492791)
    x = (x ^ (x >>> 13)) * 1274126177
    return low + (((x ^ (x >>> 16)) >>> 0) % (high - low))
  }
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) gray[y * W + x] = value((x / block) | 0, (y / block) | 0)
  return gray
}

function rgba(gray: Uint8Array): Uint8ClampedArray {
  const out = new Uint8ClampedArray(gray.length * 4)
  gray.forEach((v, i) => out.set([v, v, v, 255], i * 4))
  return out
}

describe('quality measures', () => {
  it('scales the long side to 640 in both orientations, never up', () => {
    expect(qualitySize(1280, 720, 640)).toEqual({ width: 640, height: 360 })
    expect(qualitySize(720, 1280, 640)).toEqual({ width: 360, height: 640 })
    expect(qualitySize(320, 240, 640)).toEqual({ width: 320, height: 240 })
  })

  it('converts RGBA to luma with the OpenCV weights', () => {
    const px = new Uint8ClampedArray([255, 0, 0, 255, 0, 255, 0, 255, 0, 0, 255, 255, 200, 200, 200, 255])
    expect(Array.from(toGray(px, 4, 1))).toEqual([76, 150, 29, 200])
  })

  it('gives a high blur score to sharp images and ~0 to flat ones', () => {
    expect(laplacianVariance(blocks(1), W, H)).toBeGreaterThan(100)
    expect(laplacianVariance(new Uint8Array(W * H).fill(128), W, H)).toBe(0)
  })

  it('matches a hand-computed Laplacian variance', () => {
    // 3x3 with one inner pixel: variance of a single value is 0; 4x3 has two inner pixels.
    const gray = new Uint8Array([0, 0, 0, 0, 0, 10, 0, 0, 0, 0, 0, 0])
    // inner (1,1): -40 ; inner (2,1): +10  -> mean -15, variance 625
    expect(laplacianVariance(gray, 4, 3)).toBe(625)
  })

  it('measures brightness as the mean', () => {
    expect(meanBrightness(new Uint8Array([0, 100, 200]))).toBe(100)
  })

  it('hashes similar images close together and different scenes far apart', () => {
    const a = blocks(1)
    const brighter = a.map((v) => Math.min(255, v + 6))
    const hashA = perceptualHash(a, W, H)
    expect(hashA).toMatch(/^[0-9a-f]{16}$/)
    expect(hammingDistance(hashA, hashA)).toBe(0)
    expect(hammingDistance(hashA, perceptualHash(brighter, W, H))).toBeLessThan(10)
    expect(hammingDistance(hashA, perceptualHash(blocks(2), W, H))).toBeGreaterThanOrEqual(10)
    expect(hammingDistance('0000000000000000', 'ffffffffffffffff')).toBe(64)
  })
})

describe('KeyframeFilter', () => {
  const sharp = (seed: number) => measure(rgba(blocks(seed)), W, H)

  it('keeps a sharp frame, then rejects by interval, duplicate, blur and brightness', () => {
    const filter = new KeyframeFilter(thresholds)
    expect(filter.decide(sharp(1), 1000)).toEqual({ keep: true })
    expect(filter.tooSoon(1400)).toBe(true)
    expect(filter.decide(sharp(2), 1400)).toEqual({ keep: false, reason: 'interval' })
    expect(filter.decide(sharp(1), 1600)).toEqual({ keep: false, reason: 'duplicate' })
    expect(filter.decide(measure(rgba(new Uint8Array(W * H).fill(128)), W, H), 1600)).toEqual({
      keep: false,
      reason: 'blur',
    })
    expect(filter.decide(measure(rgba(blocks(3, 16, 0, 30)), W, H), 1600)).toEqual({ keep: false, reason: 'brightness' })
    expect(filter.decide(measure(rgba(blocks(3, 16, 230, 255)), W, H), 1600)).toEqual({
      keep: false,
      reason: 'brightness',
    })
    expect(filter.decide(sharp(2), 1600)).toEqual({ keep: true }) // a new scene, 600 ms later
  })

  it('uses the thresholds it was given (from the server config)', () => {
    const strict = new KeyframeFilter({ ...thresholds, blur_min_laplacian_var: 1e9 })
    expect(strict.decide(sharp(1), 0)).toEqual({ keep: false, reason: 'blur' })
    const patient = new KeyframeFilter({ ...thresholds, keyframe_min_interval_ms: 5000 })
    expect(patient.decide(sharp(1), 0)).toEqual({ keep: true })
    expect(patient.decide(sharp(2), 4000)).toEqual({ keep: false, reason: 'interval' })
  })
})

describe('uploadFrame', () => {
  const scores = { blurScore: 312.44, brightness: 127.26, phash: '0123456789abcdef' }

  it('sends the JPEG and the metadata as multipart to /api/frames', async () => {
    const fetchMock = vi.fn<typeof fetch>(async () => Response.json({ stored: true, reason: null, frame: { id: 'x' } }))
    const counters = { ...emptyCounters(), checked: 5, rejected_blur: 3 }
    const metadata = frameMetadata('s-1', new Date('2026-11-10T10:00:00Z'), scores, 12.345, counters)
    const result = await uploadFrame(new Blob(['jpeg'], { type: 'image/jpeg' }), metadata, fetchMock)

    expect(result).toEqual({ stored: true, reason: null })
    const [url, init] = fetchMock.mock.calls[0] ?? []
    expect(url).toBe('/api/frames')
    const form = init?.body as FormData
    expect((form.get('image') as File).type).toBe('image/jpeg')
    expect(JSON.parse(form.get('metadata') as string)).toEqual({
      session_id: 's-1',
      captured_at: '2026-11-10T10:00:00.000Z',
      blur_score: 312.4,
      brightness: 127.3,
      phash: '0123456789abcdef',
      filter_ms: 12.3,
      counters,
    })
  })

  it('reports a server-side rejection and throws on HTTP errors', async () => {
    const rejected = (async () => Response.json({ stored: false, reason: 'blurry', frame: null })) as typeof fetch
    expect(await uploadFrame(new Blob(), {}, rejected)).toEqual({ stored: false, reason: 'blurry' })
    const busy = (async () => new Response('', { status: 503 })) as typeof fetch
    await expect(uploadFrame(new Blob(), {}, busy)).rejects.toMatchObject({ status: 503 })
  })
})
