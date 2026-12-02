// Live video from the phone (relayed by the backend), sized for portrait pictures, with the
// connection state, fps and resolution. Only displayed, never recorded. Every picture is
// face-blurred on the server before it is sent here; if it cannot be blurred it is withheld
// (`privacyNotice`). A stalled stream covers the picture with a large banner.
import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, ShieldAlert } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { StreamViewer, type ViewerState, type ViewerStats } from './viewer.ts'

function stateText(state: ViewerState, stats: ViewerStats | null): { text: string; tone: 'ok' | 'warn' | 'bad' } {
  switch (state.kind) {
    case 'connecting':
      return { text: state.attempt > 0 ? 'Reconnecting…' : 'Connecting…', tone: 'warn' }
    case 'reconnecting':
      return {
        text: `Connection lost (${state.reason}). Retrying in ${Math.round(state.delayMs / 1000)} s, attempt ${state.attempt}.`,
        tone: 'bad',
      }
    case 'connected':
      return stats?.receiving ? { text: 'Live', tone: 'ok' } : { text: 'Waiting for the phone', tone: 'warn' }
  }
}

const TONE = { ok: 'text-ok', warn: 'text-warn', bad: 'text-bad' } as const

interface Props {
  stalled?: boolean
  /** Seconds since the newest frame (from the server), shown while stalled. */
  lastFrameAgeS?: number | null
  privacyNotice?: string | null
}

export function LiveView({ stalled = false, lastFrameAgeS = null, privacyNotice = null }: Props) {
  const videoRef = useRef<HTMLVideoElement>(null)
  const [state, setState] = useState<ViewerState>({ kind: 'connecting', attempt: 0 })
  const [stats, setStats] = useState<ViewerStats | null>(null)

  useEffect(() => {
    const viewer = new StreamViewer({
      onState: setState,
      onStats: setStats,
      onStream: (stream) => {
        if (videoRef.current) videoRef.current.srcObject = stream
        if (!stream) setStats(null)
      },
    })
    viewer.start()
    return () => viewer.stop()
  }, [])

  const { text, tone } = stateText(state, stats)
  return (
    <Card className="min-h-0 gap-3 py-4 xl:h-full" aria-labelledby="live-title" id="live" tabIndex={-1}>
      <CardHeader className="px-4">
        <CardTitle className="flex flex-wrap items-center gap-2 text-lg">
          <h2 id="live-title">Live view</h2>
          <Badge variant="outline" className={TONE[tone]}>
            {text}
          </Badge>
        </CardTitle>
      </CardHeader>
      <CardContent className="flex min-h-0 flex-1 flex-col justify-center px-4">
        <div className="relative mx-auto aspect-[9/16] max-h-[68vh] w-full max-w-sm overflow-hidden rounded-lg bg-black xl:max-h-full">
          <video
            ref={videoRef}
            autoPlay
            muted
            playsInline
            aria-label="Live picture from the phone, faces blurred"
            className="h-full w-full object-contain"
            hidden={privacyNotice !== null}
          />
          {privacyNotice && (
            <div
              role="alert"
              className="absolute inset-0 flex flex-col items-center justify-center gap-3 bg-sos p-6 text-center text-sos-foreground"
            >
              <ShieldAlert className="size-12" aria-hidden />
              <p className="text-lg font-bold">{privacyNotice}</p>
            </div>
          )}
          {stalled && !privacyNotice && (
            <div
              role="alert"
              className="absolute inset-x-0 top-0 flex items-center gap-3 bg-black/85 p-4 text-lg font-bold text-[#fbbf24]"
            >
              <AlertTriangle className="size-8 shrink-0" aria-hidden />
              <span>
                Stalled — showing the last frame
                {lastFrameAgeS != null ? ` (${lastFrameAgeS.toFixed(0)} s old)` : ''}
              </span>
            </div>
          )}
        </div>
        <p className="mt-2 text-center text-sm text-muted-foreground">
          {stats?.receiving && stats.width
            ? `${stats.width}×${stats.height} · ${stats.fps != null ? stats.fps.toFixed(1) : '?'} fps · ${stats.framesDecoded} frames`
            : 'No video yet'}
        </p>
      </CardContent>
    </Card>
  )
}
