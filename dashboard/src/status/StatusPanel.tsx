// System status panel: backend health, external services and resources. Polls every 5 s.
import { useEffect, useState } from 'react'
import { fetchSystemStatus, formatUptime, type SystemStatus } from '../api/system.ts'

const POLL_MS = 5000

export function StatusPanel() {
  const [status, setStatus] = useState<SystemStatus | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    const load = () =>
      fetchSystemStatus()
        .then((s) => {
          if (!cancelled) {
            setStatus(s)
            setError(null)
          }
        })
        .catch((err: unknown) => {
          if (!cancelled) setError(err instanceof Error ? err.message : String(err))
        })
    void load()
    const id = window.setInterval(() => void load(), POLL_MS)
    return () => {
      cancelled = true
      window.clearInterval(id)
    }
  }, [])

  if (error) return <section className="panel bad">Backend not reachable: {error}</section>
  if (!status) return <section className="panel">Loading status…</section>

  const r = status.resources
  return (
    <section className="panel">
      <h2>
        System <span className={`badge ${status.status}`}>{status.status}</span>
      </h2>
      <dl>
        <dt>Version</dt>
        <dd>{status.version}</dd>
        <dt>Uptime</dt>
        <dd>{formatUptime(status.uptime_s)}</dd>
        <dt>Strategy</dt>
        <dd>{status.strategy}</dd>
        <dt>Vision provider</dt>
        <dd>{status.vision_provider}</dd>
        <dt>Device</dt>
        <dd>{status.device}</dd>
        <dt>Backend CPU</dt>
        <dd>{r.process_cpu_percent.toFixed(1)}% of all cores</dd>
        <dt>CPU / RAM</dt>
        <dd>
          {r.cpu_percent.toFixed(0)}% · {(r.ram_used_mb / 1024).toFixed(1)} /{' '}
          {(r.ram_total_mb / 1024).toFixed(1)} GB
        </dd>
        <dt>Queue</dt>
        <dd>{status.queue_depth}</dd>
      </dl>
      <h3>Services</h3>
      <ul>
        {Object.entries(status.checks).map(([name, c]) => (
          <li key={name} className={c.ok ? 'ok' : 'bad'}>
            {name}: {c.ok ? `ok (${c.latency_ms ?? '?'} ms)` : c.detail}
          </li>
        ))}
      </ul>
    </section>
  )
}
