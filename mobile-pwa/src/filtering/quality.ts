// Frame quality measures, computed on a greyscale image whose long side is 640 px
// (`quality_resize_px`). Same definitions as the server (backend/app/processing/quality.py), so
// the two blur scores are comparable:
//   blur score  = variance of the 3x3 Laplacian [0 1 0; 1 -4 1; 0 1 0] of the luma image
//   brightness  = mean luma (0-255)
//   phash       = 64-bit DCT perceptual hash (32x32 -> low 8x8 -> above/below median)
// Pure functions without DOM access: they run in the Web Worker and in unit tests.

// Pixel loops over typed arrays: every index is in bounds by construction, and `!` keeps the
// inner loops free of per-pixel fallbacks.
/* eslint-disable @typescript-eslint/no-non-null-assertion */

/** Long side scaled down to `maxSide` (never up), aspect ratio kept. */
export function qualitySize(width: number, height: number, maxSide: number): { width: number; height: number } {
  const scale = Math.min(1, maxSide / Math.max(width, height))
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)) }
}

/** RGBA pixels (canvas ImageData) -> luma, same weights as OpenCV's BGR2GRAY. */
export function toGray(rgba: Uint8ClampedArray, width: number, height: number): Uint8Array {
  const gray = new Uint8Array(width * height)
  for (let i = 0, p = 0; i < gray.length; i++, p += 4) {
    gray[i] = (0.299 * rgba[p]! + 0.587 * rgba[p + 1]! + 0.114 * rgba[p + 2]! + 0.5) | 0
  }
  return gray
}

export function meanBrightness(gray: Uint8Array): number {
  let sum = 0
  for (let i = 0; i < gray.length; i++) sum += gray[i]!
  return gray.length ? sum / gray.length : 0
}

/** Variance of the Laplacian over the inner pixels: low = blurry (few edges). */
export function laplacianVariance(gray: Uint8Array, width: number, height: number): number {
  if (width < 3 || height < 3) return 0
  let sum = 0
  let sumSq = 0
  for (let y = 1; y < height - 1; y++) {
    const row = y * width
    for (let x = 1; x < width - 1; x++) {
      const i = row + x
      const v = gray[i - width]! + gray[i + width]! + gray[i - 1]! + gray[i + 1]! - 4 * gray[i]!
      sum += v
      sumSq += v * v
    }
  }
  const n = (width - 2) * (height - 2)
  const mean = sum / n
  return sumSq / n - mean * mean
}

const HASH_SIDE = 32
const HASH_LOW = 8
// cos((2x + 1) * u * PI / 64) for u < 8, x < 32
const COS = new Float64Array(HASH_LOW * HASH_SIDE)
for (let u = 0; u < HASH_LOW; u++) {
  for (let x = 0; x < HASH_SIDE; x++) COS[u * HASH_SIDE + x] = Math.cos(((2 * x + 1) * u * Math.PI) / (2 * HASH_SIDE))
}

/** Box-average the image down to 32x32. */
function shrink(gray: Uint8Array, width: number, height: number): Float64Array {
  const out = new Float64Array(HASH_SIDE * HASH_SIDE)
  for (let ty = 0; ty < HASH_SIDE; ty++) {
    const y0 = Math.floor((ty * height) / HASH_SIDE)
    const y1 = Math.max(y0 + 1, Math.floor(((ty + 1) * height) / HASH_SIDE))
    for (let tx = 0; tx < HASH_SIDE; tx++) {
      const x0 = Math.floor((tx * width) / HASH_SIDE)
      const x1 = Math.max(x0 + 1, Math.floor(((tx + 1) * width) / HASH_SIDE))
      let sum = 0
      let count = 0
      for (let y = y0; y < y1 && y < height; y++) {
        for (let x = x0; x < x1 && x < width; x++) {
          sum += gray[y * width + x]!
          count++
        }
      }
      out[ty * HASH_SIDE + tx] = count ? sum / count : 0
    }
  }
  return out
}

/** 64-bit perceptual hash as 16 lowercase hex characters. */
export function perceptualHash(gray: Uint8Array, width: number, height: number): string {
  const small = shrink(gray, width, height)
  // Separable DCT-II, only the 8 lowest frequencies in each direction.
  const rows = new Float64Array(HASH_SIDE * HASH_LOW) // [y][u]
  for (let y = 0; y < HASH_SIDE; y++) {
    for (let u = 0; u < HASH_LOW; u++) {
      let sum = 0
      for (let x = 0; x < HASH_SIDE; x++) sum += small[y * HASH_SIDE + x]! * COS[u * HASH_SIDE + x]!
      rows[y * HASH_LOW + u] = sum
    }
  }
  const low: number[] = []
  for (let v = 0; v < HASH_LOW; v++) {
    for (let u = 0; u < HASH_LOW; u++) {
      let sum = 0
      for (let y = 0; y < HASH_SIDE; y++) sum += rows[y * HASH_LOW + u]! * COS[v * HASH_SIDE + y]!
      low.push(sum)
    }
  }
  const sorted = low.slice(1).sort((a, b) => a - b) // skip the DC term (overall brightness)
  const median = (sorted[31]! + sorted[30]!) / 2
  let hex = ''
  for (let nibble = 0; nibble < 16; nibble++) {
    let value = 0
    for (let bit = 0; bit < 4; bit++) value = (value << 1) | (low[nibble * 4 + bit]! > median ? 1 : 0)
    hex += value.toString(16)
  }
  return hex
}

const BITS = [0, 1, 1, 2, 1, 2, 2, 3, 1, 2, 2, 3, 2, 3, 3, 4]

/** Number of differing bits between two 16-character hex hashes. */
export function hammingDistance(a: string, b: string): number {
  let distance = 0
  for (let i = 0; i < 16; i++) distance += BITS[parseInt(a[i]!, 16) ^ parseInt(b[i]!, 16)]!
  return distance
}

export interface Scores {
  blurScore: number
  brightness: number
  phash: string
}

export function measure(rgba: Uint8ClampedArray, width: number, height: number): Scores {
  const gray = toGray(rgba, width, height)
  return {
    blurScore: laplacianVariance(gray, width, height),
    brightness: meanBrightness(gray),
    phash: perceptualHash(gray, width, height),
  }
}
