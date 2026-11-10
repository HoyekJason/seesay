// Stream summary (as measured by the server) and the latest stream events.
import type { EventStream, ServerEvent } from './events.ts'

function describe(e: ServerEvent): string {
  const short = (v: unknown) => (typeof v === 'string' ? v.slice(0, 8) : '')
  switch (e.type) {
    case 'publisher.offered':
      return `Phone offered a stream (session ${short(e.session_id)})${e.replaced ? ', replacing the previous one' : ''}`
    case 'publisher.connected':
      return `Phone connected (session ${short(e.session_id)})`
    case 'publisher.disconnected':
      return `Phone disconnected: ${String(e.reason)} (session ${short(e.session_id)})`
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
      <p className="server-stream">
        {stream
          ? stream.live
            ? `Server receives ${stream.width ?? '?'}×${stream.height ?? '?'} at ${stream.fps.toFixed(1)} fps · ${stream.viewers} viewer(s)`
            : `No phone streaming · ${stream.viewers} viewer(s)`
          : 'Waiting for server events…'}
      </p>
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
