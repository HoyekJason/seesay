// Client for GET /api/system/status (same origin; Vite proxies /api to the backend).

export interface CheckResult {
  ok: boolean
  latency_ms: number | null
  detail: string | null
}

export interface SystemStatus {
  status: 'ok' | 'degraded'
  version: string
  uptime_s: number
  vision_provider: string
  device: string
  models_loaded: Record<string, boolean>
  queue_depth: number
  enrichment_queue_depth?: number
  enrichment_skipped?: number
  /** Gemini requests since midnight Pacific time (Google's quota day). */
  gemini_requests_today?: number | null
  gemini_daily_limit?: number
  /** Face and head-area regions blurred since local midnight (0.9.0). */
  faces_blurred_today?: number | null
  /** 0.9.1: "elevenlabs" when the server has a key, else "device" (the phone's own voice). */
  voice_provider?: string
  /** 0.13.0: YOLO-World on keyframes (doors, stairs, poles): switched on, and running. */
  world_detection_enabled?: boolean
  world_detection_running?: boolean
  /** 0.13.1: Arabic OCR (only while the phone's language is Arabic). */
  arabic_ocr_enabled?: boolean
  arabic_ocr_loaded?: boolean
  elevenlabs_chars_today?: number | null
  elevenlabs_credits_today?: number | null
  elevenlabs_daily_char_limit?: number
  resources: {
    cpu_percent: number
    process_cpu_percent: number
    ram_used_mb: number
    ram_total_mb: number
    gpu: string | null
  }
  checks: Record<string, CheckResult>
}

export async function fetchSystemStatus(fetchImpl: typeof fetch = fetch): Promise<SystemStatus> {
  const res = await fetchImpl('/api/system/status', { headers: { Accept: 'application/json' } })
  if (!res.ok) throw new Error(`Server answered ${res.status}`)
  const body = (await res.json()) as Partial<SystemStatus>
  if ((body.status !== 'ok' && body.status !== 'degraded') || !body.checks || !body.resources) {
    throw new Error('Unexpected status from server')
  }
  return body as SystemStatus
}

export function formatUptime(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  return h > 0 ? `${h}h ${m}m` : m > 0 ? `${m}m ${s % 60}s` : `${s}s`
}

/** GET /api/system/config: what the dashboard needs from it. */
export interface SystemConfig {
  server_sample_fps: number
  frame_retention_minutes: number
}

export async function fetchSystemConfig(fetchImpl: typeof fetch = fetch): Promise<SystemConfig> {
  const res = await fetchImpl('/api/system/config', { headers: { Accept: 'application/json' } })
  if (!res.ok) throw new Error(`Server answered ${res.status}`)
  return (await res.json()) as SystemConfig
}

/** "120 / 3000 chars" — ElevenLabs characters today against the daily limit; null without it. */
export function voiceUsage(
  status: Pick<SystemStatus, 'voice_provider' | 'elevenlabs_chars_today' | 'elevenlabs_daily_char_limit'> | null,
): string | null {
  if (!status || status.voice_provider !== 'elevenlabs' || status.elevenlabs_chars_today == null) return null
  return `${status.elevenlabs_chars_today} / ${status.elevenlabs_daily_char_limit ?? '?'} chars`
}

/** "37 / 500" — Gemini requests today against the daily limit, or null when unknown. */
export function geminiUsage(status: Pick<SystemStatus, 'gemini_requests_today' | 'gemini_daily_limit'> | null): string | null {
  if (!status || status.gemini_requests_today == null) return null
  return `${status.gemini_requests_today} / ${status.gemini_daily_limit ?? '?'}`
}
