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
  strategy: 'server_only' | 'hybrid' | 'hybrid_ai'
  vision_provider: string
  device: string
  models_loaded: Record<string, boolean>
  queue_depth: number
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
