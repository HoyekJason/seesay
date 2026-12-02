// GET /api/system/status every 5 s and GET /api/system/config until it arrives, shared by the header,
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
    let haveConfig = false
    // The config is asked for until it arrives (0.13.3: fetched only once, a dashboard opened
    // before the backend — or before signing in — kept showing "Retention ?").
    const loadConfig = () =>
      fetchSystemConfig()
        .then((c) => {
          if (cancelled) return
          haveConfig = true
          setConfig(c)
        })
        .catch(() => undefined) // tried again with the next status poll
    const load = () => {
      if (!haveConfig) void loadConfig()
      return fetchSystemStatus()
        .then((s) => {
          if (cancelled) return
          setStatus(s)
          setError(null)
        })
        .catch((err: unknown) => {
          if (!cancelled) setError(err instanceof Error ? err.message : String(err))
        })
    }
    void load()
    const id = window.setInterval(() => void load(), POLL_MS)
    return () => {
      cancelled = true
      window.clearInterval(id)
    }
  }, [])

  return { status, config, error }
}
