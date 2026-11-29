// The ElevenLabs answer audio and its fallback to the phone's own voice (0.9.1).
import { base64ToBytes, playAnswerAudio, START_TIMEOUT_MS, type VoicePlayer } from './answerAudio'

class FakePlayer implements VoicePlayer {
  volume = 1
  rate = 1
  played = false
  removed = false
  listener: ((status: { playing: boolean; didJustFinish: boolean }) => void) | null = null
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
  addListener(_event: 'playbackStatusUpdate', listener: (status: { playing: boolean; didJustFinish: boolean }) => void) {
    this.listener = listener
    return { remove: () => (this.listener = null) }
  }
  emit(playing: boolean, didJustFinish = false) {
    this.listener?.({ playing, didJustFinish })
  }
}

function setup(base64 = 'SUQzBAAAAAAA') {
  const events: string[] = []
  let player: FakePlayer | null = null
  const written: Uint8Array[] = []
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
    onDone: () => events.push('done'),
    onFail: (reason) => events.push(`fail:${reason}`),
  })
  return { events, playback, player: () => player!, written }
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
})
