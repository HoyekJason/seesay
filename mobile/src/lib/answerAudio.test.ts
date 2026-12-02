// The ElevenLabs answer audio and its fallback to the phone's own voice (0.9.1).
import { base64ToBytes, playAnswerAudio, START_TIMEOUT_MS, type AudioEnd, type PlayerStatus, type VoicePlayer } from './answerAudio'
import { logWarning, takeWarningLog, WARNING_LOG_MAX } from './phoneLog'

class FakePlayer implements VoicePlayer {
  volume = 1
  rate = 1
  played = false
  removed = false
  listener: ((status: PlayerStatus) => void) | null = null
  constructor(readonly uri: string) {}
  play() {
    this.played = true
  }
  pause() {}
  remove() {
    this.removed = true
  }
  setPlaybackRate(rate: number) {
    this.rate = rate
  }
  addListener(_event: 'playbackStatusUpdate', listener: (status: PlayerStatus) => void) {
    this.listener = listener
    return { remove: () => (this.listener = null) }
  }
  emit(playing: boolean, didJustFinish = false, currentTime?: number, duration?: number) {
    this.listener?.({ playing, didJustFinish, currentTime, duration })
  }
}

function setup(base64 = 'SUQzBAAAAAAA') {
  const events: string[] = []
  let player: FakePlayer | null = null
  const written: Uint8Array[] = []
  const ends: AudioEnd[] = []
  const playback = playAnswerAudio({
    base64,
    writeFile: (bytes) => {
      written.push(bytes)
      return 'file:///cache/answer.mp3'
    },
    createPlayer: (uri) => (player = new FakePlayer(uri)),
    rate: 1.25,
    volume: 0.5,
    onStart: () => events.push('start'),
    onDone: (end) => {
      events.push('done')
      ends.push(end)
    },
    onFail: (reason) => events.push(`fail:${reason}`),
  })
  return { events, ends, playback, player: () => player!, written }
}

describe('ElevenLabs answer audio', () => {
  beforeEach(() => jest.useFakeTimers())
  afterEach(() => jest.useRealTimers())

  it('decodes base64 like the platform does', () => {
    expect(Array.from(base64ToBytes('SUQz'))).toEqual([73, 68, 51]) // "ID3"
    expect(Array.from(base64ToBytes('AQID'))).toEqual([1, 2, 3])
    expect(Array.from(base64ToBytes('AQ=='))).toEqual([1])
  })

  it('writes the file, plays it with the voice settings and reports start and end', () => {
    const { events, player, written } = setup()
    expect(written[0]?.slice(0, 3)).toEqual(new Uint8Array([73, 68, 51]))
    expect(player().uri).toBe('file:///cache/answer.mp3')
    expect(player().played).toBe(true)
    expect(player().volume).toBe(0.5)
    expect(player().rate).toBe(1.25)
    player().emit(true)
    player().emit(false, true)
    expect(events).toEqual(['start', 'done'])
    expect(player().removed).toBe(true)
  })

  it('no sound within 3 s: falls back to the phone voice once', () => {
    const { events, player } = setup()
    jest.advanceTimersByTime(START_TIMEOUT_MS + 1)
    player().emit(true) // too late: ignored
    expect(events).toEqual(['fail:timeout'])
    expect(player().removed).toBe(true)
  })

  it('a sound that started is not cut by the 3 s timer', () => {
    const { events, player } = setup()
    player().emit(true)
    jest.advanceTimersByTime(START_TIMEOUT_MS * 3)
    expect(events).toEqual(['start'])
  })

  it('no audio or a player error: falls back at once', () => {
    expect(setup('').events).toEqual(['fail:no_audio'])
    const events: string[] = []
    playAnswerAudio({
      base64: 'SUQz',
      writeFile: () => {
        throw new Error('disk full')
      },
      createPlayer: () => new FakePlayer('x'),
      rate: 1,
      volume: 1,
      onStart: () => events.push('start'),
      onDone: () => events.push('done'),
      onFail: (reason) => events.push(`fail:${reason}`),
    })
    expect(events).toEqual(['fail:player_error'])
  })

  it('a tap stops the audio (it counts as finished, no fallback)', () => {
    const { events, playback, player } = setup()
    player().emit(true)
    expect(playback.stop()).toBe(true)
    expect(playback.stop()).toBe(false)
    jest.advanceTimersByTime(START_TIMEOUT_MS * 2)
    expect(events).toEqual(['start', 'done'])
    expect(player().removed).toBe(true)
  })

  // Playback log (0.13.4): why the answer stopped, logging only.
  it('logs a full playback as finished, with the length and position', () => {
    const { ends, player } = setup()
    player().emit(true, false, 0, 8.9)
    player().emit(true, false, 8.8, 8.9)
    player().emit(false, true, 8.9, 8.9)
    expect(ends).toEqual([{ reason: 'finished', audioS: 8.9, positionS: 8.9, iosPaused: false }])
  })

  it('logs "ios-ended" when the player finishes well before the end, and an iOS pause', () => {
    const { ends, player } = setup()
    player().emit(true, false, 0, 8.9)
    player().emit(false, false, 6.4, 8.9) // paused by iOS, nobody stopped it
    player().emit(false, true, 6.4, 8.9)
    expect(ends).toEqual([{ reason: 'ios-ended', audioS: 8.9, positionS: 6.4, iosPaused: true }])
  })

  it('logs who stopped it: tap by default, or the reason given', () => {
    const a = setup()
    a.player().emit(true, false, 1, 5)
    a.playback.stop()
    const b = setup()
    b.player().emit(true, false, 2, 5)
    b.playback.stop('sos')
    expect(a.ends[0]?.reason).toBe('tap')
    expect(b.ends[0]).toEqual({ reason: 'sos', audioS: 5, positionS: 2, iosPaused: false })
  })
})

describe('warning log', () => {
  it('keeps the last 20 outcomes and empties itself when taken', () => {
    takeWarningLog()
    logWarning('Chair ahead.', 'spoken', 1000)
    logWarning('Door ahead.', 'dropped-extra', 1170)
    expect(takeWarningLog(3170)).toEqual([
      { text: 'Chair ahead.', outcome: 'spoken', ago_s: 2.2 },
      { text: 'Door ahead.', outcome: 'dropped-extra', ago_s: 2 },
    ])
    expect(takeWarningLog()).toEqual([])
    for (let i = 0; i < WARNING_LOG_MAX + 5; i++) logWarning(`w${i}`, 'busy', 0)
    const all = takeWarningLog(0)
    expect(all).toHaveLength(WARNING_LOG_MAX)
    expect(all[0]?.text).toBe('w5')
  })
})
