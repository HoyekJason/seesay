// Client for GET /api/system/config (same origin; Vite proxies /api to the backend).

export type Strategy = 'server_only' | 'hybrid' | 'hybrid_ai'

export interface Thresholds {
  quality_resize_px: number
  blur_min_laplacian_var: number
  brightness_min: number
  brightness_max: number
  clahe_below_brightness: number
  phash_min_hamming_distance: number
  keyframe_max_per_second: number
  keyframe_min_interval_ms: number
  keyframe_check_interval_ms: number
  keyframe_jpeg_quality: number
  ocr_keep_confidence: number
  ocr_uncertain_below: number
  retrieval_top_k: number
}

export interface SystemConfig {
  strategy: Strategy
  server_sample_fps: number
  frame_retention_minutes: number
  thresholds: Thresholds
  frame_max_upload_bytes: number
  ice_servers: RTCIceServer[]
}

const STRATEGIES: readonly Strategy[] = ['server_only', 'hybrid', 'hybrid_ai']

export async function fetchSystemConfig(fetchImpl: typeof fetch = fetch): Promise<SystemConfig> {
  const res = await fetchImpl('/api/system/config', { headers: { Accept: 'application/json' } })
  if (!res.ok) throw new Error(`Server answered ${res.status}`)
  const body = (await res.json()) as Partial<SystemConfig>
  if (!body.strategy || !STRATEGIES.includes(body.strategy) || !body.thresholds) {
    throw new Error('Unexpected config from server')
  }
  return body as SystemConfig
}
