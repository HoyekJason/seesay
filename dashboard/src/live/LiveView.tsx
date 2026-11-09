// Live video from the phone (relayed by the backend), with connection state, fps and resolution.
// The live video is only displayed, never recorded.
import { useEffect, useRef, useState } from 'react'
import { StreamViewer, type ViewerState, type ViewerStats } from './viewer.ts'

function stateText(state: ViewerState, stats: ViewerStats | null): { text: string; tone: 'ok' | 'wait' | 'bad' } {
  switch (state.kind) {
    case 'connecting':
      return { text: state.attempt > 0 ? 'Reconnecting…' : 'Connecting…', tone: 'wait' }
    case 'reconnecting':
      return {
        text: `Connection lost (${state.reason}). Retrying in ${Math.round(state.delayMs / 1000)} s, attempt ${state.attempt}.`,
        tone: 'bad',
      }
    case 'connected':
      return stats?.receiving ? { text: 'Live', tone: 'ok' } : { text: 'Connected — waiting for the phone to stream', tone: 'wait' }
  }
}

export function LiveView() {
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
    <section className="panel live">
      <h2>
        Live view <span className={`badge ${tone}`}>{text}</span>
      </h2>
      <video ref={videoRef} autoPlay muted playsInline className="live-video" />
      <p className="live-stats">
        {stats?.receiving && stats.width
          ? `${stats.width}×${stats.height} · ${stats.fps != null ? stats.fps.toFixed(1) : '?'} fps · ${stats.framesDecoded} frames`
          : 'No video yet'}
      </p>
    </section>
  )
}
