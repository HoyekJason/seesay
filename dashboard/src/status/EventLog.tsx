// Stream summary (as measured by the server) and the latest stream events.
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
    default:
      return e.type
  }
}

export function EventLog({ events }: { events: EventStream }) {
  const { connected, log, stream } = events
  return (
    <section className="panel">
      <h2>
        Stream events <span className={`badge ${connected ? 'ok' : 'bad'}`}>{connected ? 'connected' : 'offline'}</span>
      </h2>
      <p className="server-stream">{describeStream(stream)}</p>
      {privacyMessage(stream) && (
        <p role="alert" className="stream-stalled">
          {privacyMessage(stream)}
        </p>
      )}
      {stream?.live && stream.stalled && (
        <p role="alert" className="stream-stalled">
          Stream stalled: the phone is connected but no frame has arrived for a few seconds.
        </p>
      )}
      <ol className="event-log">
        {log.map((e, i) => (
          <li key={`${e.at ?? ''}-${i}`}>
            <time>{e.at ? new Date(e.at).toLocaleTimeString() : ''}</time> {describe(e)}
          </li>
        ))}
      </ol>
    </section>
  )
}
