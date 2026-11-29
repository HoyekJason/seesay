// GET /api/system/status every 5 s and GET /api/system/config once, shared by the header,
// the privacy panel and the system panel (one poll for the whole page).
import { useEffect, useState } from 'react'
import { fetchSystemConfig, fetchSystemStatus, type SystemConfig, type SystemStatus } from '../api/system.ts'

const POLL_MS = 5000

export interface SystemState {
  status: SystemStatus | null
  config: SystemConfig | null
  error: string | null
}

export function useSystemStatus(): SystemState {
  const [status, setStatus] = useState<SystemStatus | null>(null)
  const [config, setConfig] = useState<SystemConfig | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    const load = () =>
      fetchSystemStatus()
        .then((s) => {
          if (cancelled) return
          setStatus(s)
          setError(null)
        })
        .catch((err: unknown) => {
          if (!cancelled) setError(err instanceof Error ? err.message : String(err))
        })
    void load()
    const id = window.setInterval(() => void load(), POLL_MS)
    fetchSystemConfig()
      .then((c) => {
        if (!cancelled) setConfig(c)
      })
      .catch(() => undefined) // the retention line then says "unknown"
    return () => {
      cancelled = true
      window.clearInterval(id)
    }
  }, [])

  return { status, config, error }
}
