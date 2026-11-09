// Publishes the camera stream to the backend and keeps it up: on failure (or 3 s stuck in
// "disconnected") it reconnects to the SAME session with backoff. A new session is only created
// by pressing Start again.

import { backoffDelay } from './backoff.ts'
import { HttpError, postOffer, waitForIceGathering } from './signaling.ts'

export type PublisherState =
  | { kind: 'connecting'; attempt: number }
  | { kind: 'live' }
  | { kind: 'reconnecting'; attempt: number; delayMs: number; reason: string }
  | { kind: 'fatal'; message: string }

const DISCONNECTED_GRACE_MS = 3000

export class StreamPublisher {
  private pc: RTCPeerConnection | null = null
  private attempt = 0
  private stopped = true
  private retryTimer: ReturnType<typeof setTimeout> | undefined
  private graceTimer: ReturnType<typeof setTimeout> | undefined
  private readonly stream: MediaStream
  private readonly sessionId: string
  private readonly iceServers: RTCIceServer[]
  private readonly onState: (state: PublisherState) => void

  constructor(
    stream: MediaStream,
    sessionId: string,
    iceServers: RTCIceServer[],
    onState: (state: PublisherState) => void,
  ) {
    this.stream = stream
    this.sessionId = sessionId
    this.iceServers = iceServers
    this.onState = onState
  }

  start(): void {
    this.stopped = false
    this.attempt = 0
    void this.connect()
  }

  stop(): void {
    this.stopped = true
    this.clearTimers()
    this.closePc()
  }

  private async connect(): Promise<void> {
    this.closePc()
    this.onState({ kind: 'connecting', attempt: this.attempt })
    const pc = new RTCPeerConnection({ iceServers: this.iceServers })
    this.pc = pc
    for (const track of this.stream.getVideoTracks()) {
      pc.addTransceiver(track, { direction: 'sendonly', streams: [this.stream] })
    }
    pc.addEventListener('connectionstatechange', () => this.onPcState(pc))

    try {
      await pc.setLocalDescription(await pc.createOffer())
      await waitForIceGathering(pc)
      if (pc !== this.pc || !pc.localDescription) return
      const answer = await postOffer(this.sessionId, pc.localDescription)
      if (pc !== this.pc) return
      await pc.setRemoteDescription(answer)
    } catch (err) {
      if (pc !== this.pc || this.stopped) return
      if (err instanceof HttpError && err.status === 404) {
        this.stop()
        this.onState({ kind: 'fatal', message: 'The server no longer knows this session. Press Start again.' })
        return
      }
      this.scheduleReconnect(err instanceof Error ? err.message : String(err))
    }
  }

  private onPcState(pc: RTCPeerConnection): void {
    if (pc !== this.pc || this.stopped) return
    switch (pc.connectionState) {
      case 'connected':
        clearTimeout(this.graceTimer)
        this.attempt = 0
        this.onState({ kind: 'live' })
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
    this.clearTimers()
    this.closePc()
    const delayMs = backoffDelay(this.attempt)
    this.attempt += 1
    this.onState({ kind: 'reconnecting', attempt: this.attempt, delayMs, reason })
    this.retryTimer = setTimeout(() => void this.connect(), delayMs)
  }

  private clearTimers(): void {
    clearTimeout(this.retryTimer)
    clearTimeout(this.graceTimer)
  }

  private closePc(): void {
    // Closing the connection does not stop the camera tracks; the caller owns the stream.
    this.pc?.close()
    this.pc = null
  }
}
