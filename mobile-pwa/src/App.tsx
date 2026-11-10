// Phone screen: one large Start/Stop button, a camera preview and a spoken-friendly status line.
// Start = open the rear camera, create a session, publish over WebRTC (auto-reconnects).
// In the hybrid strategies it also runs the keyframe filter (Web Worker) and uploads kept frames.
// Stop = close the connection, release the camera and the screen wake lock.
import { useCallback, useEffect, useRef, useState } from 'react'
import { fetchSystemConfig, type SystemConfig } from './api/system.ts'
import { CameraError, cameraErrorMessage, cameraPreflight, openRearCamera } from './camera/camera.ts'
import { ScreenWakeLock } from './camera/wakeLock.ts'
import { KeyframeSampler, type KeyframeStats } from './filtering/index.ts'
import { loadDeviceId, saveDeviceId } from './streaming/device.ts'
import { StreamPublisher, type PublisherState } from './streaming/publisher.ts'
import { createSession } from './streaming/signaling.ts'

type Phase =
  | { kind: 'idle'; message: string }
  | { kind: 'starting'; message: string }
  | { kind: 'streaming'; message: string; live: boolean }
  | { kind: 'error'; message: string }

const preflight = cameraPreflight()

function describe(state: PublisherState): Phase {
  switch (state.kind) {
    case 'connecting':
      return { kind: 'streaming', live: false, message: state.attempt > 0 ? 'Reconnecting…' : 'Connecting to the server…' }
    case 'live':
      return { kind: 'streaming', live: true, message: 'Streaming. The camera is live.' }
    case 'reconnecting':
      return {
        kind: 'streaming',
        live: false,
        message: `Connection lost. Reconnecting in ${Math.round(state.delayMs / 1000)} s (attempt ${state.attempt}).`,
      }
    case 'fatal':
      return { kind: 'error', message: state.message }
  }
}

export default function App() {
  const [config, setConfig] = useState<SystemConfig | null>(null)
  const [serverError, setServerError] = useState<string | null>(null)
  const [phase, setPhase] = useState<Phase>(
    preflight ? { kind: 'error', message: cameraErrorMessage(preflight) } : { kind: 'idle', message: 'Ready. Press Start.' },
  )
  const [resolution, setResolution] = useState<string | null>(null)
  const [keyframes, setKeyframes] = useState<KeyframeStats | null>(null)

  const videoRef = useRef<HTMLVideoElement>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const publisherRef = useRef<StreamPublisher | null>(null)
  const samplerRef = useRef<KeyframeSampler | null>(null)
  const wakeLockRef = useRef(new ScreenWakeLock())

  useEffect(() => {
    fetchSystemConfig()
      .then(setConfig)
      .catch((err: unknown) => setServerError(err instanceof Error ? err.message : String(err)))
  }, [])

  const release = useCallback(() => {
    publisherRef.current?.stop()
    publisherRef.current = null
    samplerRef.current?.stop()
    samplerRef.current = null
    setKeyframes(null)
    streamRef.current?.getTracks().forEach((t) => t.stop())
    streamRef.current = null
    if (videoRef.current) videoRef.current.srcObject = null
    setResolution(null)
    void wakeLockRef.current.release()
  }, [])

  useEffect(() => release, [release]) // stop everything if the page unmounts

  const start = useCallback(async () => {
    setPhase({ kind: 'starting', message: 'Opening the camera…' })
    try {
      const stream = await openRearCamera()
      streamRef.current = stream
      if (videoRef.current) videoRef.current.srcObject = stream

      const track = stream.getVideoTracks()[0]
      const s = track?.getSettings()
      if (s?.width && s.height) setResolution(`${s.width}×${s.height}${s.frameRate ? ` @ ${Math.round(s.frameRate)} fps` : ''}`)
      track?.addEventListener('ended', () => {
        release()
        setPhase({ kind: 'error', message: 'The camera stopped. Press Start again.' })
      })

      setPhase({ kind: 'starting', message: 'Starting a session…' })
      const session = await createSession(loadDeviceId())
      saveDeviceId(session.device_id)
      if (!streamRef.current) return // stopped while waiting

      const publisher = new StreamPublisher(stream, session.id, config?.ice_servers ?? [], (state) => {
        if (state.kind === 'fatal') release()
        setPhase(describe(state))
      })
      publisherRef.current = publisher
      publisher.start()

      // The phone filters and uploads keyframes only in the hybrid strategies; in server_only
      // the server samples the stream itself. Thresholds come from the server config.
      if (config && session.strategy !== 'server_only' && videoRef.current) {
        const sampler = new KeyframeSampler(
          videoRef.current,
          session.id,
          config.thresholds,
          config.frame_max_upload_bytes,
          setKeyframes,
        )
        samplerRef.current = sampler
        sampler.start()
      }
      void wakeLockRef.current.acquire()
    } catch (err) {
      release()
      const message =
        err instanceof CameraError
          ? err.message
          : `Could not reach the server: ${err instanceof Error ? err.message : String(err)}`
      setPhase({ kind: 'error', message })
    }
  }, [config, release])

  const stop = useCallback(() => {
    release()
    setPhase({ kind: 'idle', message: 'Stopped. Press Start to stream again.' })
  }, [release])

  const running = phase.kind === 'starting' || phase.kind === 'streaming'
  const statusClass = phase.kind === 'error' ? 'bad' : phase.kind === 'streaming' && phase.live ? 'ok' : ''

  return (
    <main>
      <h1>Describe the World</h1>

      <button
        type="button"
        className={`main-button ${running ? 'stop' : 'start'}`}
        onClick={running ? stop : () => void start()}
        disabled={preflight !== null}
      >
        {running ? 'Stop' : 'Start'}
      </button>

      <p role="status" aria-live="polite" className={`status ${statusClass}`}>
        {phase.message}
      </p>

      <video ref={videoRef} className="preview" autoPlay muted playsInline hidden={!running} aria-label="Camera preview" />

      <ul className="details">
        <li>
          {serverError
            ? `Server not reachable: ${serverError}`
            : config
              ? `Server connected. Mode: ${config.strategy}.`
              : 'Contacting the server…'}
        </li>
        {resolution && <li>Camera: {resolution}</li>}
        {keyframes && (
          <li>
            Keyframes: {keyframes.checked} checked, {keyframes.uploaded} sent, {keyframes.stored} stored
            {keyframes.lastError ? ` (last problem: ${keyframes.lastError})` : ''}
          </li>
        )}
      </ul>
    </main>
  )
}
