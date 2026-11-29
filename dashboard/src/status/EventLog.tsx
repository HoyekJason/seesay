// Stream summary (as measured by the server) and the latest stream events, in a collapsible
// section (closed by default: the header already shows the state).
import { Card, CardContent } from '@/components/ui/card'
import { describeStream, privacyMessage, type EventStream, type ServerEvent } from './events.ts'

function describe(e: ServerEvent): string {
  const short = (v: unknown) => (typeof v === 'string' ? v.slice(0, 8) : '')
  switch (e.type) {
    case 'publisher.offered':
      return `Phone offered a stream (session ${short(e.session_id)})${e.replaced ? ', replacing the previous one' : ''}`
    case 'publisher.connected':
      return `Phone connected (session ${short(e.session_id)})`
    case 'publisher.disconnected':
      return `Phone disconnected: ${String(e.reason)} (session ${short(e.session_id)})`
    case 'stream.stalled':
      return `Stream stalled: no frame for ${String(e.seconds)} s${e.had_frames ? '' : ' (no frame received yet)'}`
    case 'stream.resumed':
      return 'Stream resumed'
    case 'privacy.unavailable':
      return `Privacy filter unavailable (${String(e.reason)}): live picture withheld`
    case 'privacy.restored':
      return 'Privacy filter working again'
    case 'stream.minute':
      return (
        `Minute ${String(e.minute)}: ${String(e.frames)} frames, ${String(e.fps)} fps` +
        (typeof e.jpeg_bytes === 'number' ? `, ${(e.jpeg_bytes / 1024).toFixed(0)} kB per picture` : '') +
        (e.width ? `, ${String(e.width)}×${String(e.height)}` : '')
      )
    case 'viewer.joined':
      return `Viewer ${String(e.viewer_id)} joined — ${String(e.viewers)} watching`
    case 'viewer.left':
      return `Viewer ${String(e.viewer_id)} left (${String(e.reason)}) — ${String(e.viewers)} watching`
    case 'sos.raised':
      return 'SOS raised'
    case 'sos.seen':
      return 'SOS marked as seen'
    case 'phone.settings':
      return e.connected === false ? 'Phone settings: phone disconnected' : 'Phone reported its settings'
    default:
      return e.type
  }
}

export function EventLog({ events }: { events: EventStream }) {
  const { connected, log, stream } = events
  return (
    <Card className="py-3">
      <CardContent className="px-4">
        <details>
          <summary className="cursor-pointer text-lg font-semibold">
            <h2 className="inline">Stream events</h2>{' '}
            <span className={connected ? 'text-sm text-ok' : 'text-sm text-bad'}>{connected ? 'connected' : 'offline'}</span>
            <span className="ml-3 text-sm font-normal text-muted-foreground">{describeStream(stream)}</span>
          </summary>
          {privacyMessage(stream) && (
            <p role="alert" className="mt-2 text-bad">
              {privacyMessage(stream)}
            </p>
          )}
          <ol className="mt-2 max-h-64 space-y-0.5 overflow-y-auto text-sm">
            {log.map((e, i) => (
              <li key={`${e.at ?? ''}-${i}`}>
                <time className="mr-2 text-muted-foreground">{e.at ? new Date(e.at).toLocaleTimeString() : ''}</time>
                {describe(e)}
              </li>
            ))}
          </ol>
        </details>
      </CardContent>
    </Card>
  )
}
