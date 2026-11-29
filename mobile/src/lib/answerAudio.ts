// The answer spoken by ElevenLabs (0.9.1). The server sends the MP3 as base64 in the answer; the
// app writes it to a cache file and plays it with expo-audio. If there is no audio, the player
// fails, or the sound has not started within START_TIMEOUT_MS (3 s), the app speaks with its own
// voice (expo-speech) as before — the answer is never lost. A tap stops either one.
//
// No React and no Expo imports here: the file writer and the player are passed in, so the
// fallback rules are unit-tested with fakes (answerAudio.test.ts).

export const START_TIMEOUT_MS = 3000

/** What the code needs from an expo-audio AudioPlayer. */
export interface VoicePlayer {
  volume: number
  play(): void
  pause(): void
  remove(): void
  setPlaybackRate(rate: number): void
  addListener(
    event: 'playbackStatusUpdate',
    listener: (status: { playing: boolean; didJustFinish: boolean }) => void,
  ): { remove(): void }
}

export interface AnswerAudioOptions {
  base64: string
  /** Writes the bytes to a file and returns its URI (expo-file-system in the app). */
  writeFile: (bytes: Uint8Array) => string
  createPlayer: (uri: string) => VoicePlayer
  rate: number
  volume: number
  onStart: () => void
  onDone: () => void
  /** No sound: speak with the phone's own voice instead (reason for the log). */
  onFail: (reason: 'no_audio' | 'player_error' | 'timeout') => void
  timers?: Pick<typeof globalThis, 'setTimeout' | 'clearTimeout'>
}

export interface AnswerPlayback {
  /** Stop now (tap while speaking); returns true when the audio was still playing. */
  stop(): boolean
}

const ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'

/** Plain base64 → bytes (no Buffer or atob needed in React Native). */
export function base64ToBytes(base64: string): Uint8Array {
  const clean = base64.replace(/[^A-Za-z0-9+/]/g, '')
  const out = new Uint8Array(Math.floor((clean.length * 3) / 4))
  let bits = 0
  let value = 0
  let o = 0
  for (const char of clean) {
    value = (value << 6) | ALPHABET.indexOf(char)
    bits += 6
    if (bits >= 8) {
      bits -= 8
      out[o++] = (value >> bits) & 255
    }
  }
  return out.subarray(0, o)
}

export function playAnswerAudio(options: AnswerAudioOptions): AnswerPlayback {
  const timers = options.timers ?? globalThis
  let player: VoicePlayer | null = null
  let subscription: { remove(): void } | null = null
  let started = false
  let finished = false

  const cleanup = () => {
    timers.clearTimeout(timer)
    subscription?.remove()
    subscription = null
    try {
      player?.pause()
      player?.remove()
    } catch {
      // already gone
    }
    player = null
  }
  const fail = (reason: 'no_audio' | 'player_error' | 'timeout') => {
    if (finished) return
    finished = true
    cleanup()
    options.onFail(reason)
  }

  const timer = timers.setTimeout(() => {
    if (!started) fail('timeout')
  }, START_TIMEOUT_MS)

  try {
    const bytes = base64ToBytes(options.base64)
    if (bytes.length === 0) {
      fail('no_audio')
      return { stop: () => false }
    }
    player = options.createPlayer(options.writeFile(bytes))
    player.volume = options.volume
    player.setPlaybackRate(options.rate)
    subscription = player.addListener('playbackStatusUpdate', (status) => {
      if (finished) return
      if (status.playing && !started) {
        started = true
        timers.clearTimeout(timer)
        options.onStart()
      }
      if (status.didJustFinish) {
        finished = true
        cleanup()
        options.onDone()
      }
    })
    player.play()
  } catch {
    fail('player_error')
  }

  return {
    stop() {
      if (finished) return false
      finished = true
      cleanup()
      options.onDone()
      return true
    },
  }
}
