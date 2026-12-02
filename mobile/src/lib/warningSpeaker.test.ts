// Obstacle warnings on the phone (0.13.2 fix): beep, then the phrase; never during a question.
import { BEEP_MS, WAITING_MAX_AGE_MS, WarningSpeaker, type WarningDeps } from './warningSpeaker'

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
    expect(outcomes).toEqual(['Door ahead.=busy'])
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
})
