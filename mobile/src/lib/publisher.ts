// StillPublisher: sends the camera's still pictures to the backend over WS /ws/publish.
//
// Expo Go cannot load a native WebRTC module, so there is no video track: the app takes one
// picture at a time and sends it as a JPEG. Rules (see backend/app/api/publish.py):
//   - one picture at a time: the next is taken only after the server acknowledged the previous
//     one (or a timeout), so a slow network lowers the rate instead of building a backlog;
//   - a picture is skipped when the socket still has unsent bytes buffered;
//   - if the socket drops, reconnect with backoff (1, 2, 4, 8, 10 s) to the SAME session;
//     a new session is created only by pressing Start again.
// No React and no Expo imports here: the camera is passed in as a function, so the class can be
// unit-tested with fakes.

import { backoffDelay, packFrame, parseServerMessage, type ServerMessage } from './protocol'
import type { ObstacleWarning } from './obstacles'
import { authHeaders, type ServerUrls } from './server'

export interface Picture {
  base64: string
  width: number
  height: number
}

export type PublisherState =
  | { kind: 'starting'; message: string }
  | { kind: 'connecting'; attempt: number }
  | { kind: 'live' }
  | { kind: 'reconnecting'; attempt: number; delayMs: number; reason: string }
  | { kind: 'stopped'; reason: string | null }

export interface PublisherStats {
  /** Pictures acknowledged by the server since Start. */
  acked: number
  /** Pictures per second over the last few seconds. */
  fps: number
  /** Mean JPEG size over the same window, in bytes. */
  meanBytes: number
  /** Last picture's size as the server stored it in memory. */
  width: number
  height: number
  /** Time from "send" to the server's ack, in ms. */
  roundTripMs: number
  /** Time takePictureAsync needed, in ms. */
  captureMs: number
  skippedBuffered: number
  serverErrors: number
  reconnects: number
  /** Whether this WebSocket reports bufferedAmount at all (React Native may not). */
  bufferedAmountSupported: boolean
  secondsRunning: number
}

export interface PublisherOptions {
  urls: ServerUrls
  token: string
  takePicture: () => Promise<Picture>
  onState: (state: PublisherState) => void
  onStats: (stats: PublisherStats) => void
  /** The settings to report to the dashboard when the connection opens (0.9.0). */
  getSettingsReport?: () => Record<string, unknown>
  /** The dashboard asked to change settings; answer with `sendJson` (settings.applied). */
  onSettingsChange?: (id: string, changes: Record<string, unknown>) => void
  /** The server warns of an obstacle (0.11.0); the app decides whether to say it. */
  onObstacle?: (warning: ObstacleWarning) => void
  /** Injected for tests. */
  createSocket?: (url: string, headers: Record<string, string>) => WebSocket
  fetchImpl?: typeof fetch
  now?: () => number
}

const ACK_TIMEOUT_MS = 5000
const STATS_WINDOW_MS = 5000
const CONNECT_TIMEOUT_MS = 8000

function defaultSocket(url: string, headers: Record<string, string>): WebSocket {
  // React Native's WebSocket accepts request headers as a third argument (not in the web
  // standard): this is how the access token is sent without putting it in the URL.
  const NativeWebSocket = WebSocket as unknown as new (
    url: string,
    protocols?: string[] | null,
    options?: { headers: Record<string, string> },
  ) => WebSocket
  const socket = new NativeWebSocket(url, null, { headers })
  socket.binaryType = 'arraybuffer'
  return socket
}

export class StillPublisher {
  private socket: WebSocket | null = null
  private sessionId: string | null = null

  /** The server session of the current stream (voice questions are linked to it). */
  get currentSessionId(): string | null {
    return this.sessionId
  }
  private running = false
  private attempt = 0
  private retryTimer: ReturnType<typeof setTimeout> | undefined
  private loopToken = 0
  private pendingAck: ((message: ServerMessage | null) => void) | null = null
  private recent: { at: number; bytes: number }[] = []
  private startedAt = 0
  private stats: PublisherStats = {
    acked: 0,
    fps: 0,
    meanBytes: 0,
    width: 0,
    height: 0,
    roundTripMs: 0,
    captureMs: 0,
    skippedBuffered: 0,
    serverErrors: 0,
    reconnects: 0,
    bufferedAmountSupported: false,
    secondsRunning: 0,
  }
  private readonly options: PublisherOptions
  private readonly now: () => number

  constructor(options: PublisherOptions) {
    this.options = options
    this.now = options.now ?? Date.now
  }

  /** Create a session, then connect and start sending. */
  async start(): Promise<void> {
    if (this.running) return
    this.running = true
    this.attempt = 0
    this.startedAt = this.now()
    this.options.onState({ kind: 'starting', message: 'Starting a session' })
    try {
      this.sessionId = await this.createSession()
    } catch (err) {
      this.running = false
      this.options.onState({ kind: 'stopped', reason: `Could not reach the server: ${describe(err)}` })
      return
    }
    if (this.running) this.connect()
  }

  stop(reason: string | null = null): void {
    if (!this.running) return
    this.running = false
    clearTimeout(this.retryTimer)
    this.loopToken += 1
    this.resolveAck(null)
    this.closeSocket()
    this.options.onState({ kind: 'stopped', reason })
  }

  /** Send a JSON message on the stream's socket (settings report or confirmation); false when
   * there is no open connection. */
  sendJson(message: Record<string, unknown>): boolean {
    const socket = this.socket
    if (!socket || socket.readyState !== 1) return false
    try {
      socket.send(JSON.stringify(message))
      return true
    } catch {
      return false
    }
  }

  private async createSession(): Promise<string> {
    const { urls, token } = this.options
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), CONNECT_TIMEOUT_MS)
    try {
      const res = await (this.options.fetchImpl ?? fetch)(`${urls.http}/api/sessions`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json', ...authHeaders(token) },
        body: JSON.stringify({ label: 'expo-go' }),
        signal: controller.signal,
      })
      if (res.status === 401) throw new Error('the access token was not accepted')
      if (!res.ok) throw new Error(`server answered ${res.status}`)
      const body = (await res.json()) as { id?: unknown }
      if (typeof body.id !== 'string') throw new Error('unexpected answer from the server')
      return body.id
    } finally {
      clearTimeout(timer)
    }
  }

  private connect(): void {
    if (!this.running || !this.sessionId) return
    this.closeSocket()
    this.options.onState({ kind: 'connecting', attempt: this.attempt })
    const { urls, token } = this.options
    const url = `${urls.ws}/ws/publish?session_id=${this.sessionId}`
    const socket = (this.options.createSocket ?? defaultSocket)(url, authHeaders(token))
    this.socket = socket
    let opened = false

    socket.onopen = () => {
      if (socket !== this.socket) return
      opened = true
      this.attempt = 0
      this.stats.bufferedAmountSupported = typeof socket.bufferedAmount === 'number'
      socket.send(JSON.stringify({ type: 'hello', now_ms: this.now() }))
      const report = this.options.getSettingsReport?.()
      if (report) socket.send(JSON.stringify({ type: 'settings', settings: report }))
      this.options.onState({ kind: 'live' })
      void this.captureLoop(socket, ++this.loopToken)
    }
    socket.onmessage = (event: MessageEvent) => {
      if (socket !== this.socket) return
      const message = parseServerMessage(event.data)
      if (message?.type === 'settings.set') this.options.onSettingsChange?.(message.id, message.changes)
      else if (message?.type === 'obstacle.warning') this.options.onObstacle?.(message)
      else if (message && message.type !== 'hello') this.resolveAck(message)
    }
    socket.onerror = () => {
      // Details arrive in onclose; nothing to do here.
    }
    socket.onclose = (event: CloseEvent) => {
      if (socket !== this.socket) return
      this.socket = null
      this.resolveAck(null)
      if (!this.running) return
      if (event.code === 4404) return this.stop('The server no longer knows this session. Press Start again.')
      if (event.code === 4401) return this.stop('The access token was not accepted. Check it in Settings.')
      if (event.code === 4409) return this.stop('Another device took over the stream.')
      this.scheduleReconnect(opened ? 'connection lost' : 'could not connect')
    }
  }

  private scheduleReconnect(reason: string): void {
    const delayMs = backoffDelay(this.attempt)
    this.attempt += 1
    this.stats.reconnects += 1
    this.options.onState({ kind: 'reconnecting', attempt: this.attempt, delayMs, reason })
    clearTimeout(this.retryTimer)
    this.retryTimer = setTimeout(() => this.connect(), delayMs)
  }

  /** Take a picture, send it, wait for the ack — one at a time, for as long as this socket lives. */
  private async captureLoop(socket: WebSocket, token: number): Promise<void> {
    const alive = () => this.running && token === this.loopToken && socket === this.socket && socket.readyState === 1
    while (alive()) {
      if (typeof socket.bufferedAmount === 'number' && socket.bufferedAmount > 0) {
        // The previous picture has not left the phone yet: skip this turn.
        this.stats.skippedBuffered += 1
        await sleep(100)
        continue
      }
      let picture: Picture
      const captureStart = this.now()
      try {
        picture = await this.options.takePicture()
      } catch {
        await sleep(300) // camera not ready or busy: try again shortly
        continue
      }
      const capturedAt = this.now()
      this.stats.captureMs = capturedAt - captureStart
      if (!alive()) return
      let frame: ArrayBuffer
      try {
        frame = packFrame(picture.base64, capturedAt)
      } catch {
        continue
      }
      const sentAt = this.now()
      const reply = this.waitForAck()
      try {
        socket.send(frame)
      } catch {
        this.resolveAck(null)
        return // the socket is going down; onclose handles the reconnect
      }
      const message = await reply
      if (!alive()) return
      if (message?.type === 'ack') {
        const at = this.now()
        this.stats.acked += 1
        this.stats.roundTripMs = at - sentAt
        this.stats.width = message.width
        this.stats.height = message.height
        this.recent.push({ at, bytes: message.bytes })
      } else if (message?.type === 'error') {
        this.stats.serverErrors += 1
      }
      this.publishStats()
    }
  }

  private waitForAck(): Promise<ServerMessage | null> {
    return new Promise((resolve) => {
      const timer = setTimeout(() => this.resolveAck(null), ACK_TIMEOUT_MS)
      this.pendingAck = (message) => {
        clearTimeout(timer)
        resolve(message)
      }
    })
  }

  private resolveAck(message: ServerMessage | null): void {
    const pending = this.pendingAck
    this.pendingAck = null
    pending?.(message)
  }

  private publishStats(): void {
    const now = this.now()
    this.recent = this.recent.filter((entry) => now - entry.at <= STATS_WINDOW_MS)
    const span = Math.min(STATS_WINDOW_MS, Math.max(1000, now - this.startedAt))
    this.stats.fps = Math.round((this.recent.length / (span / 1000)) * 10) / 10
    this.stats.meanBytes = this.recent.length
      ? Math.round(this.recent.reduce((sum, entry) => sum + entry.bytes, 0) / this.recent.length)
      : 0
    this.stats.secondsRunning = Math.round((now - this.startedAt) / 1000)
    this.options.onStats({ ...this.stats })
  }

  private closeSocket(): void {
    const socket = this.socket
    this.socket = null
    if (socket) {
      socket.onopen = socket.onmessage = socket.onerror = socket.onclose = null
      try {
        socket.close()
      } catch {
        // already closed
      }
    }
  }
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function describe(err: unknown): string {
  if (err instanceof Error) return err.name === 'AbortError' ? 'no answer (timeout)' : err.message
  return String(err)
}
