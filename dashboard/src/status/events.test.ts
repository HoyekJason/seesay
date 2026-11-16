import { expect, it } from 'vitest'
import { describeStream, eventsUrl, privacyMessage, type StreamSnapshot } from './events.ts'

it('uses wss on https pages and ws on http pages, same host', () => {
  expect(eventsUrl({ protocol: 'https:', host: 'localhost:5174' })).toBe('wss://localhost:5174/ws/events')
  expect(eventsUrl({ protocol: 'http:', host: '192.168.40.101:5174' })).toBe('ws://192.168.40.101:5174/ws/events')
})

const snapshot: StreamSnapshot = {
  live: true,
  session_id: 's',
  publisher_state: 'connected',
  fps: 2.4,
  width: 1280,
  height: 720,
  frames_total: 30,
  viewers: 1,
  transport: 'websocket',
  jpeg_bytes: 184320,
  last_frame_age_s: 0.4,
  stalled: false,
}

it('describes a still-picture stream with rate, picture size and frame age', () => {
  expect(describeStream(snapshot)).toBe(
    'Server receives 1280×720 at 2.4 fps · 180 kB per picture · newest frame 0.4 s old · 1 viewer(s)',
  )
})

it('describes the idle and unknown states, and a WebRTC stream without picture size', () => {
  expect(describeStream(null)).toBe('Waiting for server events…')
  expect(describeStream({ ...snapshot, live: false })).toBe('No phone streaming · 1 viewer(s)')
  expect(describeStream({ ...snapshot, jpeg_bytes: null, last_frame_age_s: null })).toBe(
    'Server receives 1280×720 at 2.4 fps · 1 viewer(s)',
  )
})

it('says why the live picture is withheld, and nothing when the filter works', () => {
  expect(privacyMessage(snapshot)).toBeNull()
  expect(privacyMessage({ ...snapshot, privacy_filter: 'ok' })).toBeNull()
  expect(privacyMessage({ ...snapshot, privacy_filter: 'unavailable', privacy_reason: 'models_not_loaded' })).toBe(
    'Privacy filter unavailable: the face-detection models are not loaded. The live picture is withheld.',
  )
  expect(privacyMessage({ ...snapshot, privacy_filter: 'unavailable', privacy_reason: 'detection_failed' })).toContain(
    'face detection failed',
  )
  expect(privacyMessage({ ...snapshot, live: false, privacy_filter: 'unavailable' })).toBeNull()
})
