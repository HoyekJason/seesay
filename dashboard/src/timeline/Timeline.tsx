// Frame timeline: thumbnails of the stored keyframes, newest first, updated live from
// /ws/events (`frame.stored`, `frame.rejected`, `frames.expired`). Frames disappear when their
// retention time passes. Every image shown here is the stored, face-blurred version.
import { useEffect, useState } from 'react'
import type { EventStream } from '../status/events.ts'
import { dropExpired, fetchFrames, frameFromEvent, mergeFrames, type FrameItem } from './frames.ts'

const EXPIRY_CHECK_MS = 10_000

interface Counts {
  stored: number
  rejected: number
  lastReason: string | null
}

export function Timeline({ events }: { events: EventStream }) {
  const { subscribe, connected } = events
  const [frames, setFrames] = useState<FrameItem[]>([])
  const [error, setError] = useState<string | null>(null)
  const [counts, setCounts] = useState<Counts>({ stored: 0, rejected: 0, lastReason: null })

  // (Re)load the list whenever the events socket (re)connects, so nothing is missed in between.
  useEffect(() => {
    let cancelled = false
    fetchFrames()
      .then((items) => {
        if (cancelled) return
        setFrames((prev) => mergeFrames(prev, items))
        setError(null)
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err))
      })
    return () => {
      cancelled = true
    }
  }, [connected])

  useEffect(
    () =>
      subscribe((event) => {
        if (event.type === 'frame.stored') {
          const frame = frameFromEvent(event)
          if (frame) setFrames((prev) => mergeFrames(prev, [frame]))
          setCounts((c) => ({ ...c, stored: c.stored + 1 }))
        } else if (event.type === 'frame.rejected') {
          setCounts((c) => ({ ...c, rejected: c.rejected + 1, lastReason: String(event.reason) }))
        } else if (event.type === 'frames.expired' && Array.isArray(event.frame_ids)) {
          const ids = event.frame_ids.filter((id): id is string => typeof id === 'string')
          setFrames((prev) => dropExpired(prev, Date.now(), ids))
        }
      }),
    [subscribe],
  )

  useEffect(() => {
    const timer = setInterval(() => setFrames((prev) => dropExpired(prev, Date.now())), EXPIRY_CHECK_MS)
    return () => clearInterval(timer)
  }, [])

  return (
    <section className="panel timeline">
      <h2>
        Frame timeline <span className="badge">{frames.length} stored</span>
      </h2>
      <p className="timeline-summary">
        {error
          ? `Could not load frames: ${error}`
          : `Since this page opened: ${counts.stored} kept, ${counts.rejected} rejected by the server` +
            (counts.lastReason ? ` (last reason: ${counts.lastReason})` : '') +
            '. Faces are blurred before a frame is stored.'}
      </p>
      {frames.length === 0 ? (
        <p className="timeline-empty">No stored frames yet.</p>
      ) : (
        <ol className="timeline-grid">
          {frames.map((frame) => (
            <li key={frame.id}>
              <a href={frame.image_url} target="_blank" rel="noreferrer">
                <img
                  src={frame.thumb_url}
                  alt={`Keyframe captured at ${new Date(frame.captured_at).toLocaleTimeString()}`}
                  loading="lazy"
                />
              </a>
              <span className="timeline-caption">
                <time dateTime={frame.captured_at}>{new Date(frame.captured_at).toLocaleTimeString()}</time>
                {frame.faces_blurred > 0 && <span className="badge">{frame.faces_blurred} blurred</span>}
                {frame.source === 'server' && <span className="badge">server</span>}
              </span>
            </li>
          ))}
        </ol>
      )}
    </section>
  )
}
