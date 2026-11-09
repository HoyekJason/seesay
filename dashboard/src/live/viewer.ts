// Receives the live video from POST /api/stream/watch and keeps the connection up.
// The server-side track follows the current publisher, so when the phone stops and starts again
// the video resumes on the same connection. This class only reconnects when its own connection
// fails (backend restart, network change), with backoff.

import { backoffDelay } from './backoff.ts'
import { computeFps, readInboundVideo, type InboundVideo } from './stats.ts'

export type ViewerState =
  | { kind: 'connecting'; attempt: number }
  | { kind: 'connected' }
  | { kind: 'reconnecting'; attempt: number; delayMs: number; reason: string }

export interface ViewerStats {
  fps: number | null
  width: number | null
  height: number | null
  framesDecoded: number
  receiving: boolean // frames arrived during the last sample
}

export interface ViewerCallbacks {
  onState: (state: ViewerState) => void
  onStream: (stream: MediaStream | null) => void
  onStats: (stats: ViewerStats) => void
}

const DISCONNECTED_GRACE_MS = 3000
const STATS_INTERVAL_MS = 1000

async function postWatch(offer: RTCSessionDescription): Promise<RTCSessionDescriptionInit> {
  const res = await fetch('/api/stream/watch', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sdp: offer.sdp, type: offer.type }),
  })
  if (!res.ok) throw new Error(`Server answered ${res.status}`)
  return (await res.json()) as RTCSessionDescriptionInit
}

function waitForIceGathering(pc: RTCPeerConnection, timeoutMs = 3000): Promise<void> {
  if (pc.iceGatheringState === 'complete') return Promise.resolve()
  return new Promise((resolve) => {
    const done = () => {
      clearTimeout(timer)
      pc.removeEventListener('icegatheringstatechange', check)
      resolve()
    }
    const check = () => {
      if (pc.iceGatheringState === 'complete') done()
    }
    const timer = setTimeout(done, timeoutMs)
    pc.addEventListener('icegatheringstatechange', check)
  })
}

export class StreamViewer {
  private pc: RTCPeerConnection | null = null
  private attempt = 0
  private stopped = true
  private retryTimer: ReturnType<typeof setTimeout> | undefined
  private graceTimer: ReturnType<typeof setTimeout> | undefined
  private statsTimer: ReturnType<typeof setInterval> | undefined
  private lastSample: InboundVideo | null = null
  private readonly cb: ViewerCallbacks

  constructor(callbacks: ViewerCallbacks) {
    this.cb = callbacks
  }

  start(): void {
    this.stopped = false
    this.attempt = 0
    void this.connect()
    this.statsTimer = setInterval(() => void this.sampleStats(), STATS_INTERVAL_MS)
  }

  stop(): void {
    this.stopped = true
    clearTimeout(this.retryTimer)
    clearTimeout(this.graceTimer)
    clearInterval(this.statsTimer)
    this.closePc()
  }

  private async connect(): Promise<void> {
    this.closePc()
    this.cb.onState({ kind: 'connecting', attempt: this.attempt })
    const pc = new RTCPeerConnection()
    this.pc = pc
    pc.addTransceiver('video', { direction: 'recvonly' })
    pc.addEventListener('track', (e) => this.cb.onStream(e.streams[0] ?? new MediaStream([e.track])))
    pc.addEventListener('connectionstatechange', () => this.onPcState(pc))
    try {
      await pc.setLocalDescription(await pc.createOffer())
      await waitForIceGathering(pc)
      if (pc !== this.pc || !pc.localDescription) return
      const answer = await postWatch(pc.localDescription)
      if (pc !== this.pc) return
      await pc.setRemoteDescription(answer)
    } catch (err) {
      if (pc === this.pc && !this.stopped) this.scheduleReconnect(err instanceof Error ? err.message : String(err))
    }
  }

  private onPcState(pc: RTCPeerConnection): void {
    if (pc !== this.pc || this.stopped) return
    switch (pc.connectionState) {
      case 'connected':
        clearTimeout(this.graceTimer)
        this.attempt = 0
        this.cb.onState({ kind: 'connected' })
        break
      case 'disconnected':
        clearTimeout(this.graceTimer)
        this.graceTimer = setTimeout(() => {
          if (pc === this.pc && pc.connectionState === 'disconnected') this.scheduleReconnect('connection lost')
        }, DISCONNECTED_GRACE_MS)
        break
      case 'failed':
        this.scheduleReconnect('connection failed')
        break
    }
  }

  private scheduleReconnect(reason: string): void {
    clearTimeout(this.retryTimer)
    clearTimeout(this.graceTimer)
    this.closePc()
    const delayMs = backoffDelay(this.attempt)
    this.attempt += 1
    this.cb.onState({ kind: 'reconnecting', attempt: this.attempt, delayMs, reason })
    this.retryTimer = setTimeout(() => void this.connect(), delayMs)
  }

  private async sampleStats(): Promise<void> {
    const pc = this.pc
    if (!pc) return
    const report = await pc.getStats().catch(() => null)
    if (!report || pc !== this.pc) return
    const cur = readInboundVideo(report.values() as Iterable<Record<string, never>>)
    if (!cur) return
    const prev = this.lastSample
    this.lastSample = cur
    this.cb.onStats({
      fps: computeFps(prev, cur),
      width: cur.width,
      height: cur.height,
      framesDecoded: cur.framesDecoded,
      receiving: prev !== null && cur.framesDecoded > prev.framesDecoded,
    })
  }

  private closePc(): void {
    this.lastSample = null
    if (this.pc) {
      this.pc.close()
      this.pc = null
      this.cb.onStream(null)
    }
  }
}
