// System panel: backend health, models, queues, resources and external services. The data comes
// from the page's single status poll (useSystemStatus).
import { Server } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { formatUptime } from '../api/system.ts'
import type { SystemState } from './useSystemStatus.ts'

export function StatusPanel({ state }: { state: SystemState }) {
  const { status, error } = state
  return (
    <Card className="gap-3 py-4" aria-labelledby="system-title">
      <CardHeader className="px-4">
        <CardTitle className="flex items-center gap-2 text-lg">
          <Server className="size-5" aria-hidden />
          <h2 id="system-title">System</h2>
          {status && (
            <Badge variant="outline" className={status.status === 'ok' ? 'text-ok' : 'text-warn'}>
              {status.status}
            </Badge>
          )}
        </CardTitle>
      </CardHeader>
      <CardContent className="px-4 text-sm">
        {error && (
          <p role="alert" className="text-bad">
            Backend not reachable: {error}
          </p>
        )}
        {!error && !status && <p>Loading status…</p>}
        {status && (
          <>
            <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
              <dt className="text-muted-foreground">Uptime</dt>
              <dd>{formatUptime(status.uptime_s)}</dd>
              <dt className="text-muted-foreground">Vision</dt>
              <dd>
                {status.vision_provider} · {status.device}
              </dd>
              <dt className="text-muted-foreground">CPU / RAM</dt>
              <dd>
                {status.resources.cpu_percent.toFixed(0)}% · {(status.resources.ram_used_mb / 1024).toFixed(1)} /{' '}
                {(status.resources.ram_total_mb / 1024).toFixed(1)} GB
              </dd>
              <dt className="text-muted-foreground">Queues</dt>
              <dd>
                analysis {status.queue_depth} · enrichment {status.enrichment_queue_depth ?? '?'} · skipped{' '}
                {status.enrichment_skipped ?? '?'}
              </dd>
              <dt className="text-muted-foreground">Doors / stairs</dt>
              <dd>
                {status.world_detection_running
                  ? 'on (YOLO-World on keyframes)'
                  : status.world_detection_enabled
                    ? 'switched on, model not loaded'
                    : 'off (WORLD_DETECTION_ENABLED=false)'}
              </dd>
              <dt className="text-muted-foreground">Arabic OCR</dt>
              <dd>
                {status.arabic_ocr_loaded
                  ? 'on (when the phone is in Arabic)'
                  : status.arabic_ocr_enabled
                    ? 'switched on, model not loaded'
                    : 'off (ARABIC_OCR_ENABLED=false)'}
              </dd>
              <dt className="text-muted-foreground">Models</dt>
              <dd>
                {Object.entries(status.models_loaded)
                  .map(([name, ok]) => `${name} ${ok ? '✓' : '✗'}`)
                  .join(' · ')}
              </dd>
            </dl>
            <ul className="mt-2 space-y-0.5">
              {Object.entries(status.checks).map(([name, c]) => (
                <li key={name} className={c.ok ? 'text-ok' : 'text-bad'}>
                  {name}: {c.ok ? `ok (${c.latency_ms ?? '?'} ms)` : c.detail}
                </li>
              ))}
            </ul>
          </>
        )}
      </CardContent>
    </Card>
  )
}
