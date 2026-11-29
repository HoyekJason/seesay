// The stored keyframes, newest first, kept up to date from /ws/events (`frame.stored`,
// `frame.rejected`, `frame.enriched`, `frames.expired`). Shared by the filmstrip and the privacy
// panel. Every image is the stored, face-blurred version.
import { useEffect, useState } from 'react'
import type { EventStream } from '../status/events.ts'
import { dropExpired, fetchFrames, frameFromEvent, markEnriched, mergeFrames, type FrameItem } from './frames.ts'

const EXPIRY_CHECK_MS = 10_000

export interface FrameCounts {
  stored: number
  rejected: number
  lastReason: string | null
}

export interface FramesState {
  frames: FrameItem[]
  counts: FrameCounts
  error: string | null
  /** Bumps when a frame gets its text, so an open detail view reloads. */
  enrichedTick: number
}

export function useFrames(events: EventStream): FramesState {
  const { subscribe, connected } = events
  const [frames, setFrames] = useState<FrameItem[]>([])
  const [error, setError] = useState<string | null>(null)
  const [counts, setCounts] = useState<FrameCounts>({ stored: 0, rejected: 0, lastReason: null })
  const [enrichedTick, setEnrichedTick] = useState(0)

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

  return { frames, counts, error, enrichedTick }
}

/** Seconds until the next stored frame expires, or null when none is stored. */
export function nextExpiryS(frames: readonly Pick<FrameItem, 'expires_at'>[], nowMs: number): number | null {
  if (frames.length === 0) return null
  const soonest = Math.min(...frames.map((frame) => Date.parse(frame.expires_at)))
  return Math.max(0, Math.round((soonest - nowMs) / 1000))
}
