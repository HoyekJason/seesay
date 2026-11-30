// Wire format of WS /ws/publish (see backend/app/api/publish.py):
//   binary message = 8 bytes big-endian capture time (epoch ms) + JPEG bytes.
// Pure functions (unit-tested); no native modules.
import { isObstacleWarning, type ObstacleWarning } from './obstacles'

const ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
const LOOKUP = new Uint8Array(128).fill(255)
for (let i = 0; i < ALPHABET.length; i++) LOOKUP[ALPHABET.charCodeAt(i)] = i

export const HEADER_BYTES = 8

/** Decoded size of a base64 string (without decoding it). */
export function base64ByteLength(base64: string): number {
  const length = base64.length
  if (length === 0) return 0
  const padding = base64.charCodeAt(length - 1) === 61 ? (base64.charCodeAt(length - 2) === 61 ? 2 : 1) : 0
  return (length / 4) * 3 - padding
}

/**
 * Build one publish message from the camera's base64 JPEG: header + bytes, decoded straight
 * into the output buffer (no intermediate copy; a 200 kB picture takes a few ms).
 */
export function packFrame(base64: string, capturedAtMs: number): ArrayBuffer {
  if (base64.length % 4 !== 0) throw new Error('invalid base64 length')
  const size = base64ByteLength(base64)
  const buffer = new ArrayBuffer(HEADER_BYTES + size)
  const view = new DataView(buffer)
  // 64-bit big-endian without BigInt: high and low 32 bits.
  view.setUint32(0, Math.floor(capturedAtMs / 0x100000000))
  view.setUint32(4, capturedAtMs >>> 0)
  const out = new Uint8Array(buffer, HEADER_BYTES)
  let o = 0
  for (let i = 0; i < base64.length; i += 4) {
    const a = LOOKUP[base64.charCodeAt(i)]!
    const b = LOOKUP[base64.charCodeAt(i + 1)]!
    const c = LOOKUP[base64.charCodeAt(i + 2)] ?? 255
    const d = LOOKUP[base64.charCodeAt(i + 3)] ?? 255
    const triple = (a << 18) | (b << 12) | ((c & 63) << 6) | (d & 63)
    if (o < size) out[o++] = (triple >> 16) & 255
    if (o < size) out[o++] = (triple >> 8) & 255
    if (o < size) out[o++] = triple & 255
  }
  return buffer
}

export type ServerMessage =
  | { type: 'hello'; max_frame_bytes: number; max_side: number; offset_ms: number }
  | { type: 'ack'; seq: number; bytes: number; width: number; height: number }
  | { type: 'error'; seq: number; reason: string }
  /** The dashboard changed settings (0.9.0): apply them and answer with settings.applied. */
  | { type: 'settings.set'; id: string; changes: Record<string, unknown> }
  /** A hazard close or approaching (0.11.0): the phone may say it (lib/obstacles.ts). */
  | ObstacleWarning

export function parseServerMessage(text: unknown): ServerMessage | null {
  if (typeof text !== 'string') return null
  try {
    const value = JSON.parse(text) as { type?: unknown }
    if (value.type === 'hello' || value.type === 'ack' || value.type === 'error') return value as ServerMessage
    if (value.type === 'obstacle.warning') return isObstacleWarning(value) ? value : null
    const set = value as { type?: unknown; id?: unknown; changes?: unknown }
    if (set.type === 'settings.set' && typeof set.id === 'string' && typeof set.changes === 'object' && set.changes !== null) {
      return value as ServerMessage
    }
  } catch {
    // not JSON: ignore
  }
  return null
}

/** Reconnect delays: 1, 2, 4, 8, then 10 s. */
export function backoffDelay(attempt: number): number {
  return Math.min(10_000, 1000 * 2 ** Math.max(0, attempt))
}
