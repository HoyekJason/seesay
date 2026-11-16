// Subscribes to WS /ws/events (proxied by Vite) with automatic reconnect.
import { useCallback, useEffect, useRef, useState } from 'react'
import { backoffDelay } from '../live/backoff.ts'

export interface ServerEvent {
  type: string
  at?: string
  [key: string]: unknown
}

export interface StreamSnapshot {
  live: boolean
  session_id: string | null
  publisher_state: string | null
  fps: number
  width: number | null
  height: number | null
  frames_total: number
  viewers: number
  /** How the phone publishes: still pictures over a WebSocket, or WebRTC. */
  transport?: 'websocket' | 'webrtc' | null
  /** Mean JPEG size of the recent still pictures, in bytes. */
  jpeg_bytes?: number | null
  /** Seconds since the newest frame was captured. */
  last_frame_age_s?: number | null
  /** No frame for a few seconds while the phone is still connected. */
  stalled?: boolean
  /** Live face blur: 'unavailable' means pictures are withheld instead of shown unblurred. */
  privacy_filter?: 'ok' | 'unavailable' | null
  privacy_reason?: string | null
  frames_withheld?: number
  live_blur_ms_median?: number | null
  view_delay_ms_median?: number | null
}

/** Why the live picture is withheld, in plain words. */
export function privacyMessage(stream: StreamSnapshot | null): string | null {
  if (!stream?.live || stream.privacy_filter !== 'unavailable') return null
  const why =
    stream.privacy_reason === 'models_not_loaded'
      ? 'the face-detection models are not loaded'
      : stream.privacy_reason === 'detection_failed'
        ? 'face detection failed'
        : 'faces cannot be blurred'
  return `Privacy filter unavailable: ${why}. The live picture is withheld.`
}

/** One line describing what the server receives right now. */
export function describeStream(stream: StreamSnapshot | null): string {
  if (!stream) return 'Waiting for server events…'
  const viewers = `${stream.viewers} viewer(s)`
  if (!stream.live) return `No phone streaming · ${viewers}`
  const parts = [`Server receives ${stream.width ?? '?'}×${stream.height ?? '?'} at ${stream.fps.toFixed(1)} fps`]
  if (stream.jpeg_bytes != null) parts.push(`${(stream.jpeg_bytes / 1024).toFixed(0)} kB per picture`)
  if (stream.last_frame_age_s != null) parts.push(`newest frame ${stream.last_frame_age_s.toFixed(1)} s old`)
  if (stream.live_blur_ms_median != null) parts.push(`face blur ${stream.live_blur_ms_median.toFixed(0)} ms`)
  parts.push(viewers)
  return parts.join(' · ')
}

const MAX_LOG = 50
const QUIET_TYPES = new Set(['stream.stats', 'stream.state']) // shown as a summary, not logged
// Keyframe events arrive several times per second: the timeline shows them, the log does not.
const isFrameEvent = (type: string) => type.startsWith('frame.') || type.startsWith('frames.')

export type EventListener = (event: ServerEvent) => void

export interface EventStream {
  connected: boolean
  log: ServerEvent[]
  stream: StreamSnapshot | null
  /** Receive every event as it arrives; returns the unsubscribe function. */
  subscribe: (listener: EventListener) => () => void
}

export function eventsUrl(loc: Pick<Location, 'protocol' | 'host'> = window.location): string {
  return `${loc.protocol === 'https:' ? 'wss' : 'ws'}://${loc.host}/ws/events`
}

/** One WebSocket for the whole dashboard: call this once (in App) and pass the result down. */
export function useEventStream(): EventStream {
  const listeners = useRef(new Set<EventListener>())
  const subscribe = useCallback((listener: EventListener) => {
    listeners.current.add(listener)
    return () => {
      listeners.current.delete(listener)
    }
  }, [])
  const [connected, setConnected] = useState(false)
  const [log, setLog] = useState<ServerEvent[]>([])
  const [stream, setStream] = useState<StreamSnapshot | null>(null)

  useEffect(() => {
    let ws: WebSocket | null = null
    let attempt = 0
    let timer: ReturnType<typeof setTimeout> | undefined
    let closed = false

    const open = () => {
      ws = new WebSocket(eventsUrl())
      ws.onopen = () => {
        attempt = 0
        setConnected(true)
      }
      ws.onmessage = (msg: MessageEvent<string>) => {
        let event: ServerEvent
        try {
          event = JSON.parse(msg.data) as ServerEvent
        } catch {
          return
        }
        listeners.current.forEach((listener) => listener(event))
        if (QUIET_TYPES.has(event.type)) setStream(event as unknown as StreamSnapshot)
        else if (!isFrameEvent(event.type)) setLog((prev) => [event, ...prev].slice(0, MAX_LOG))
      }
      ws.onclose = () => {
        setConnected(false)
        if (closed) return
        timer = setTimeout(open, backoffDelay(attempt))
        attempt += 1
      }
    }
    open()
    return () => {
      closed = true
      clearTimeout(timer)
      ws?.close()
    }
  }, [])

  return { connected, log, stream, subscribe }
}
