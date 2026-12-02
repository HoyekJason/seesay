// Privacy at a glance: regions blurred today (from the server's pipeline log, so it includes
// frames already deleted), frames stored now and when the next one expires, the retention time,
// and live pictures withheld because the privacy filter could not blur them.
import { useEffect, useState } from 'react'
import { ShieldCheck } from 'lucide-react'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import type { SystemConfig, SystemStatus } from '../api/system.ts'
import { formatDuration } from '../shell/state.ts'
import { nextExpiryS } from '../timeline/useFrames.ts'
import type { FrameItem } from '../timeline/frames.ts'
import type { StreamSnapshot } from './events.ts'

interface Props {
  status: SystemStatus | null
  config: SystemConfig | null
  frames: readonly FrameItem[]
  stream: StreamSnapshot | null
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline justify-between gap-3 border-b py-1.5 last:border-b-0">
      <dt className="text-sm text-muted-foreground">{label}</dt>
      <dd className="text-lg font-semibold tabular-nums">{value}</dd>
    </div>
  )
}

export function PrivacyPanel({ status, config, frames, stream }: Props) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(id)
  }, [])
  const expiry = nextExpiryS(frames, now)
  return (
    <Card className="gap-3 py-4" aria-labelledby="privacy-title">
      <CardHeader className="px-4">
        <CardTitle className="flex items-center gap-2 text-lg">
          <ShieldCheck className="size-5 text-ok" aria-hidden />
          <h2 id="privacy-title">Privacy</h2>
        </CardTitle>
      </CardHeader>
      <CardContent className="px-4">
        <dl>
          <Row label="Faces and heads blurred today" value={status?.faces_blurred_today != null ? String(status.faces_blurred_today) : '?'} />
          <Row label="Frames stored now" value={String(frames.length)} />
          <Row label="Next frame deleted in" value={expiry == null ? '—' : formatDuration(expiry)} />
          <Row label="Retention" value={config ? `${config.frame_retention_minutes} min` : '?'} />
          <Row label="Live pictures withheld" value={String(stream?.frames_withheld ?? 0)} />
        </dl>
        <p className="mt-2 text-xs text-muted-foreground">
          Faces are blurred before anything is stored or shown, except an enrolled keeper who consented, when the
          keeper exception is on. The live view is never recorded.
        </p>
      </CardContent>
    </Card>
  )
}
