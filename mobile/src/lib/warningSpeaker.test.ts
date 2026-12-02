// Obstacle warnings on the phone (0.13.2 fix): beep, then the phrase; never during a question.
import {
  BEEP_MS,
  PHRASE_MAX_MS,
  phraseTimeoutMs,
  SPEECH_DRAIN_MAX_MS,
  STEP_MAX_MS,
  WAITING_MAX_AGE_MS,
  WarningSpeaker,
  type WarningDeps,
} from './warningSpeaker'

function deps(overrides: Partial<WarningDeps> = {}) {
  const log: string[] = []
  const d: WarningDeps = {
    isBusy: () => false,
    setPlaybackMode: async () => {
      log.push('mode')
    },
    playBeep: () => {
      log.push('beep')
    },
    screenReader: async () => false,
    announceQueued: (text) => {
      log.push(`announce:${text}`)
    },
    speak: (text, done) => {
      log.push(`speak:${text}`)
      done()
    },
    stopSpeech: () => {
      log.push('stop')
    },
    wait: async (ms) => {
      log.push(`wait:${ms}`)
    },
    ...overrides,
  }
  return { d, log }
}

describe('WarningSpeaker', () => {
  it('sets playback mode, beeps, lets the beep end, then speaks', async () => {
    const { d, log } = deps()
    await expect(new WarningSpeaker(d).say('Door ahead.')).resolves.toBe('spoken')
    expect(log).toEqual(['mode', 'beep', `wait:${BEEP_MS}`, 'speak:Door ahead.'])
  })

  it('queues the phrase for VoiceOver instead of the phone voice', async () => {
    const { d, log } = deps({ screenReader: async () => true })
    await expect(new WarningSpeaker(d).say('درج أمامك.')).resolves.toBe('announced')
    expect(log.at(-1)).toBe('announce:درج أمامك.')
  })

  it('is completely silent during a question: no beep, no phrase', async () => {
    const { d, log } = deps({ isBusy: () => true })
    await expect(new WarningSpeaker(d).say('Door ahead.')).resolves.toBe('busy')
    expect(log).toEqual([])
  })

  it('says nothing after the beep if a question started meanwhile', async () => {
    let busy = false
    const { d, log } = deps({
      isBusy: () => busy,
      wait: async () => {
        busy = true // the user tapped during the beep
      },
    })
    await expect(new WarningSpeaker(d).say('Door ahead.')).resolves.toBe('busy')
    expect(log).toEqual(['mode', 'beep'])
  })

  it('holds ONE waiting warning and says it right after the current one', async () => {
    let finish: () => void = () => undefined
    const outcomes: string[] = []
    const { d, log } = deps({
      speak: (text, done) => {
        log.push(`speak:${text}`)
        finish = done
      },
      now: () => 1000,
      onOutcome: (text, outcome) => outcomes.push(`${text}=${outcome}`),
    })
    const speaker = new WarningSpeaker(d)
    const first = speaker.say('Chair ahead.')
    await new Promise((r) => setTimeout(r, 0))
    await expect(speaker.say('Door ahead.')).resolves.toBe('waiting')
    await expect(speaker.say('Stairs ahead.')).resolves.toBe('dropped-extra')
    expect(speaker.hasWaiting).toBe(true)
    finish()
    await expect(first).resolves.toBe('spoken')
    await new Promise((r) => setTimeout(r, 0))
    expect(log.filter((l) => l.startsWith('speak:'))).toEqual(['speak:Chair ahead.', 'speak:Door ahead.'])
    finish()
    await new Promise((r) => setTimeout(r, 0))
    expect(outcomes).toEqual(['Stairs ahead.=dropped-extra', 'Chair ahead.=spoken', 'Door ahead.=spoken'])
    expect(speaker.speaking).toBe(false)
    expect(speaker.hasWaiting).toBe(false)
  })

  it('drops the waiting warning when it is more than 2 s old', async () => {
    let finish: () => void = () => undefined
    let clock = 0
    const outcomes: string[] = []
    const { d, log } = deps({
      speak: (text, done) => {
        log.push(`speak:${text}`)
        finish = done
      },
      now: () => clock,
      onOutcome: (text, outcome) => outcomes.push(`${text}=${outcome}`),
    })
    const speaker = new WarningSpeaker(d)
    const first = speaker.say('Chair ahead.')
    await new Promise((r) => setTimeout(r, 0))
    await speaker.say('Door ahead.')
    clock = WAITING_MAX_AGE_MS + 1
    finish()
    await first
    await new Promise((r) => setTimeout(r, 0))
    expect(log.filter((l) => l.startsWith('speak:'))).toEqual(['speak:Chair ahead.'])
    expect(outcomes).toEqual(['Chair ahead.=spoken', 'Door ahead.=dropped-old'])
  })

  it('a question empties the slot: the waiting warning is never said', async () => {
    let busy = false
    const outcomes: string[] = []
    const { d, log } = deps({
      isBusy: () => busy,
      speak: (text) => {
        log.push(`speak:${text}`)
      },
      onOutcome: (text, outcome) => outcomes.push(`${text}=${outcome}`),
    })
    const speaker = new WarningSpeaker(d)
    void speaker.say('Chair ahead.')
    await new Promise((r) => setTimeout(r, 0))
    await speaker.say('Door ahead.')
    busy = true
    speaker.stop() // onQuestionStart
    await new Promise((r) => setTimeout(r, 0))
    expect(log.filter((l) => l.startsWith('speak:'))).toEqual(['speak:Chair ahead.'])
    expect(outcomes).toEqual(['Door ahead.=busy', 'Chair ahead.=stopped'])
    expect(speaker.hasWaiting).toBe(false)
  })

  it('stop() cuts the phrase when a question starts', async () => {
    const { d, log } = deps({ speak: () => undefined })
    const speaker = new WarningSpeaker(d)
    const pending = speaker.say('Door ahead.')
    await new Promise((r) => setTimeout(r, 0))
    speaker.stop()
    expect(log).toContain('stop')
    expect(speaker.speaking).toBe(false)
    void pending
  })

  // iPhone log (Dec 2): after one warning every later one was "dropped-extra" — the speech-done
  // callback never came, so the slot was never cleared.
  describe('safety timers', () => {
    beforeEach(() => jest.useFakeTimers())
    afterEach(() => jest.useRealTimers())

    it('estimates the phrase at the set speech rate + 1.5 s, at most 8 s', () => {
      expect(phraseTimeoutMs('Door ahead.')).toBe(11 * 80 + 1500)
      expect(phraseTimeoutMs('Person ahead.', 0.5)).toBe(13 * 160 + 1500) // slow voice: longer
      expect(phraseTimeoutMs('x'.repeat(200))).toBe(PHRASE_MAX_MS)
    })

    // iPhone check of 97e523a (Dec 2): "Person ahead." cut off, "Door ahead." only beeped.
    it('a second warning waits until the first phrase has really ended', async () => {
      let speaking = false
      const log: string[] = []
      const { d } = deps({
        isSpeaking: async () => speaking,
        playBeep: () => log.push(`beep (speaking=${speaking})`),
        speak: (text, done) => {
          log.push(`speak:${text}`)
          speaking = true
          setTimeout(() => {
            speaking = false // iOS finished the phrase ...
            log.push(`end:${text}`)
          }, 3000)
          done() // ... but reported "done" much earlier
        },
        now: () => 0,
      })
      const speaker = new WarningSpeaker(d)
      void speaker.say('Person ahead.')
      await jest.advanceTimersByTimeAsync(10)
      await expect(speaker.say('Door ahead.')).resolves.toBe('waiting')
      await jest.advanceTimersByTimeAsync(8000)
      expect(log).toEqual([
        'beep (speaking=false)',
        'speak:Person ahead.',
        'end:Person ahead.',
        'beep (speaking=false)', // the door's beep only after the person phrase ended
        'speak:Door ahead.',
        'end:Door ahead.',
      ])
    })

    it('the door phrase is spoken even when iOS left the previous phrase stuck', async () => {
      let stuck = true // "Person ahead." cut off, never reports its end, isSpeaking stays true
      const log: string[] = []
      const outcomes: string[] = []
      const { d } = deps({
        isSpeaking: async () => stuck,
        stopSpeech: () => {
          log.push('clear stuck speech')
          stuck = false
        },
        speak: (text, done) => {
          log.push(`speak:${text}`)
          done()
        },
        onOutcome: (text, outcome) => outcomes.push(`${text}=${outcome}`),
      })
      const result = new WarningSpeaker(d).say('Door ahead.')
      await jest.advanceTimersByTimeAsync(SPEECH_DRAIN_MAX_MS + 2000)
      await expect(result).resolves.toBe('spoken')
      expect(log).toEqual(['clear stuck speech', 'speak:Door ahead.'])
      expect(outcomes).toEqual(['Door ahead.=spoken'])
    })

    it('clears the slot when the speech-done callback never fires', async () => {
      const outcomes: string[] = []
      const spoken: string[] = []
      const { d } = deps({
        speak: (text) => {
          spoken.push(text) // never calls done
        },
        onOutcome: (text, outcome) => outcomes.push(`${text}=${outcome}`),
        now: () => 0, // the waiting one stays recent
      })
      const speaker = new WarningSpeaker(d)
      const first = speaker.say('Person ahead.')
      await jest.advanceTimersByTimeAsync(0)
      expect(speaker.speaking).toBe(true)
      await expect(speaker.say('Door coming closer.')).resolves.toBe('waiting')
      await jest.advanceTimersByTimeAsync(phraseTimeoutMs('Person ahead.'))
      await expect(first).resolves.toBe('timed-out')
      await jest.advanceTimersByTimeAsync(50) // the waiting one (under 2 s old by the fake clock)
      expect(spoken).toEqual(['Person ahead.', 'Door coming closer.'])
      await jest.advanceTimersByTimeAsync(STEP_MAX_MS)
      expect(speaker.speaking).toBe(false)
      // A warning 8 s later is said, not "dropped-extra".
      await jest.advanceTimersByTimeAsync(8000)
      void speaker.say('Chair ahead.')
      await jest.advanceTimersByTimeAsync(0)
      expect(spoken.at(-1)).toBe('Chair ahead.')
      expect(outcomes).not.toContain('Chair ahead.=dropped-extra')
      expect(outcomes.slice(0, 2)).toEqual(['Person ahead.=timed-out', 'Door coming closer.=timed-out'])
    })

    it('moves on when setting the audio mode or the beep wait never ends', async () => {
      const spoken: string[] = []
      const { d } = deps({
        setPlaybackMode: () => new Promise<void>(() => undefined), // hangs
        wait: () => new Promise<void>(() => undefined), // hangs
        speak: (text, done) => {
          spoken.push(text)
          done()
        },
      })
      const speaker = new WarningSpeaker(d)
      const result = speaker.say('Stairs ahead.')
      await jest.advanceTimersByTimeAsync(STEP_MAX_MS + BEEP_MS + 1000)
      await expect(result).resolves.toBe('spoken')
      expect(spoken).toEqual(['Stairs ahead.'])
      expect(speaker.speaking).toBe(false)
    })
  })
})
