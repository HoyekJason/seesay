// Obstacle warnings on the phone (0.13.2 fix): beep, then the phrase; never during a question.
import { BEEP_MS, WarningSpeaker, type WarningDeps } from './warningSpeaker'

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

  it('says one warning at a time', async () => {
    let finish: () => void = () => undefined
    const { d } = deps({
      speak: (_text, done) => {
        finish = done
      },
    })
    const speaker = new WarningSpeaker(d)
    const first = speaker.say('Door ahead.')
    await new Promise((r) => setTimeout(r, 0))
    await expect(speaker.say('Stairs ahead.')).resolves.toBe('already-warning')
    finish()
    await expect(first).resolves.toBe('spoken')
    expect(speaker.speaking).toBe(false)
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
