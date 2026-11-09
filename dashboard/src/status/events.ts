// Subscribes to WS /ws/events (proxied by Vite) with automatic reconnect.
import { useEffect, useState } from 'react'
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
}

const MAX_LOG = 50
const QUIET_TYPES = new Set(['stream.stats', 'stream.state']) // shown as a summary, not logged

export function eventsUrl(loc: Pick<Location, 'protocol' | 'host'> = window.location): string {
  return `${loc.protocol === 'https:' ? 'wss' : 'ws'}://${loc.host}/ws/events`
}

export function useEventStream(): { connected: boolean; log: ServerEvent[]; stream: StreamSnapshot | null } {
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
        if (QUIET_TYPES.has(event.type)) setStream(event as unknown as StreamSnapshot)
        else setLog((prev) => [event, ...prev].slice(0, MAX_LOG))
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

  return { connected, log, stream }
}
