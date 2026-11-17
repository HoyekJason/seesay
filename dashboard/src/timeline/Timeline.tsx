// Frame timeline: thumbnails of the stored keyframes, newest first, updated live from
// /ws/events (`frame.stored`, `frame.rejected`, `frames.expired`). Frames disappear when their
// retention time passes. Every image shown here is the stored, face-blurred version.
// Clicking a thumbnail shows the text read in that frame and its object labels.
import { useEffect, useState } from 'react'
import type { EventStream } from '../status/events.ts'
import { FrameDetailPanel } from './FrameDetailPanel.tsx'
import { dropExpired, fetchFrames, frameFromEvent, markEnriched, mergeFrames, type FrameItem } from './frames.ts'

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
  const [selected, setSelected] = useState<string | null>(null)
  const [enrichedTick, setEnrichedTick] = useState(0) // bumps when a frame gets its text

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
        } else if (event.type === 'frame.enriched' && typeof event.frame_id === 'string') {
          const id = event.frame_id
          setFrames((prev) => markEnriched(prev, id, event.informative === true))
          setEnrichedTick((tick) => tick + 1)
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
      {selected && (
        <FrameDetailPanel frameId={selected} refreshKey={enrichedTick} onClose={() => setSelected(null)} />
      )}
      {frames.length === 0 ? (
        <p className="timeline-empty">No stored frames yet.</p>
      ) : (
        <ol className="timeline-grid">
          {frames.map((frame) => (
            <li key={frame.id}>
              <button
                type="button"
                className={`timeline-thumb ${selected === frame.id ? 'selected' : ''}`}
                aria-pressed={selected === frame.id}
                aria-label={`Show details of the frame captured at ${new Date(frame.captured_at).toLocaleTimeString()}`}
                onClick={() => setSelected(selected === frame.id ? null : frame.id)}
              >
                <img src={frame.thumb_url} alt="" loading="lazy" />
              </button>
              <span className="timeline-caption">
                <time dateTime={frame.captured_at}>{new Date(frame.captured_at).toLocaleTimeString()}</time>
                {frame.faces_blurred > 0 && <span className="badge">{frame.faces_blurred} blurred</span>}
                {frame.informative && <span className="badge ok">info</span>}
              </span>
            </li>
          ))}
        </ol>
      )}
    </section>
  )
}
