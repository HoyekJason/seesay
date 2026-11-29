// Tap-to-talk (0.8.0): the silence detector, the states and tap rules, the state colours'
// contrast, and the new settings.
import { contrastRatio } from './contrast'
import { getLiveStats, setLiveStats, subscribeLiveStats } from './liveStats'
import { sanitize } from './settings'
import { createSilenceDetector, describeLevel, MIC_LEVEL_DB } from './silence'
import { INITIAL_TALK, isBusy, talkLabel, talkLook, talkReducer, tapAction, type TalkPhase, type TalkState } from './talk'
import { colors } from './theme'

const LOUD = -20
const QUIET = -60
const options = { silenceMs: 1500, levelDb: MIC_LEVEL_DB.normal, maxMs: 15_000 }

/** Feed the detector a level every 100 ms from `from` to `to` (inclusive) and return the first
 * verdict that is not 'keep', with its time. */
function run(detector: ReturnType<typeof createSilenceDetector>, from: number, to: number, level: number | undefined) {
  for (let t = from; t <= to; t += 100) {
    const verdict = detector.update(t, level)
    if (verdict !== 'keep') return { verdict, at: t }
  }
  return { verdict: 'keep' as const, at: to }
}

describe('silence detector', () => {
  it('sends the question 1.5 s after the speech ends', () => {
    const detector = createSilenceDetector(options)
    expect(run(detector, 0, 400, QUIET).verdict).toBe('keep')
    expect(run(detector, 500, 3000, LOUD).verdict).toBe('keep')
    expect(detector.heardSpeech).toBe(true)
    expect(run(detector, 3100, 6000, QUIET)).toEqual({ verdict: 'silence', at: 4500 })
  })

  it('a short pause inside the question does not end it', () => {
    const detector = createSilenceDetector(options)
    run(detector, 0, 1000, LOUD)
    expect(run(detector, 1100, 2000, QUIET).verdict).toBe('keep') // 1 s pause
    expect(run(detector, 2100, 3000, LOUD).verdict).toBe('keep')
    expect(run(detector, 3100, 6000, QUIET)).toEqual({ verdict: 'silence', at: 4500 })
  })

  it('uses the silence length from Settings', () => {
    const detector = createSilenceDetector({ ...options, silenceMs: 3000 })
    run(detector, 0, 1000, LOUD)
    expect(run(detector, 1100, 9000, QUIET)).toEqual({ verdict: 'silence', at: 4000 })
  })

  it('stops without sending when nothing is said in 5 s', () => {
    const detector = createSilenceDetector(options)
    expect(run(detector, 0, 10_000, QUIET)).toEqual({ verdict: 'no-speech', at: 5000 })
    expect(detector.heardSpeech).toBe(false)
  })

  it('sends at the time limit while the user keeps speaking', () => {
    const detector = createSilenceDetector(options)
    expect(run(detector, 0, 20_000, LOUD)).toEqual({ verdict: 'limit', at: 15_000 })
  })

  it('does not take the rising tone (the first 300 ms) for speech', () => {
    const detector = createSilenceDetector(options)
    run(detector, 0, 200, LOUD) // the tone
    expect(detector.heardSpeech).toBe(false)
    expect(run(detector, 300, 10_000, QUIET)).toEqual({ verdict: 'no-speech', at: 5000 })
  })

  it('the microphone level setting decides what counts as speech', () => {
    const noisy = createSilenceDetector({ ...options, levelDb: MIC_LEVEL_DB.noisy })
    expect(run(noisy, 0, 6000, -35).verdict).toBe('no-speech') // street noise is not speech
    const quiet = createSilenceDetector({ ...options, levelDb: MIC_LEVEL_DB.quiet })
    run(quiet, 0, 1000, -42) // soft speech counts in a quiet room
    expect(quiet.heardSpeech).toBe(true)
  })

  it('without a level from the phone, only the limit (or a tap) stops listening', () => {
    const detector = createSilenceDetector(options)
    expect(run(detector, 0, 20_000, undefined)).toEqual({ verdict: 'limit', at: 15_000 })
  })

  it('describes the level for the Tests meter', () => {
    expect(describeLevel(-32.4, -40)).toBe('-32 dB · speech')
    expect(describeLevel(-55, -40)).toBe('-55 dB · silence')
    expect(describeLevel(undefined, -40)).toBe('no level reported')
  })
})

describe('tap-to-talk states', () => {
  const step = (state: TalkState, ...events: Parameters<typeof talkReducer>[1][]) => events.reduce(talkReducer, state)

  it('goes Ready → Listening → Thinking → Speaking → Ready', () => {
    const listening = step(INITIAL_TALK, { type: 'listening' })
    expect(listening.phase).toBe('listening')
    const thinking = step(listening, { type: 'sent' })
    expect(thinking.phase).toBe('thinking')
    const speaking = step(thinking, { type: 'answer', text: 'A door with a sign.' })
    expect(speaking).toEqual({ phase: 'speaking', detail: 'A door with a sign.' })
    expect(step(speaking, { type: 'done' })).toEqual({ phase: 'ready', detail: null })
  })

  it('one tap does what the state says', () => {
    const taps: Record<TalkPhase, string> = {
      ready: 'listen',
      listening: 'send',
      thinking: 'still-thinking',
      speaking: 'stop-speech',
      problem: 'listen',
    }
    for (const [phase, action] of Object.entries(taps)) expect(tapAction(phase as TalkPhase)).toBe(action)
  })

  it('nothing heard: back to Ready with the note, nothing sent', () => {
    const state = step(INITIAL_TALK, { type: 'listening' }, { type: 'nothing-heard', text: "I didn't hear anything." })
    expect(state).toEqual({ phase: 'ready', detail: "I didn't hear anything." })
  })

  it('a quick tap-tap the server could not read: back to Ready from Thinking (0.9.3)', () => {
    const state = step(INITIAL_TALK, { type: 'listening' }, { type: 'sent' }, { type: 'nothing-heard', text: "I didn't hear anything." })
    expect(state).toEqual({ phase: 'ready', detail: "I didn't hear anything." })
    const speaking = step(INITIAL_TALK, { type: 'listening' }, { type: 'sent' }, { type: 'answer', text: 'x' })
    expect(step(speaking, { type: 'nothing-heard', text: 'late' })).toBe(speaking)
  })

  it('any failure is a Problem with its reason, and a tap tries again', () => {
    const state = step(INITIAL_TALK, { type: 'listening' }, { type: 'sent' }, { type: 'problem', reason: 'No answer.' })
    expect(state).toEqual({ phase: 'problem', detail: 'No answer.' })
    expect(step(state, { type: 'listening' }).phase).toBe('listening')
  })

  it('ignores events that do not fit the state (a late callback cannot jump back)', () => {
    expect(step(INITIAL_TALK, { type: 'sent' })).toBe(INITIAL_TALK)
    expect(step(INITIAL_TALK, { type: 'answer', text: 'x' })).toBe(INITIAL_TALK)
    const thinking = step(INITIAL_TALK, { type: 'listening' }, { type: 'sent' })
    expect(step(thinking, { type: 'done' })).toBe(thinking)
    expect(step(thinking, { type: 'listening' })).toBe(thinking) // a tap while thinking is ignored
  })

  it('holds other sounds while listening, thinking or speaking', () => {
    expect(['ready', 'listening', 'thinking', 'speaking', 'problem'].filter((p) => isBusy(p as TalkPhase))).toEqual([
      'listening',
      'thinking',
      'speaking',
    ])
  })

  it('every state has its own colour, icon and word, in English and French', () => {
    const phases: TalkPhase[] = ['ready', 'listening', 'thinking', 'speaking', 'problem']
    for (const lang of ['en', 'fr'] as const) {
      const looks = phases.map((phase) => talkLook(phase, lang))
      expect(new Set(looks.map((look) => look.color)).size).toBe(5)
      expect(new Set(looks.map((look) => look.icon)).size).toBe(5)
      expect(new Set(looks.map((look) => look.word)).size).toBe(5)
    }
    expect(talkLook('listening', 'fr').word).toBe('J’écoute')
  })

  it('VoiceOver reads the state and its detail', () => {
    expect(talkLabel(INITIAL_TALK, 'en')).toBe('Ready. Tap to ask a question')
    expect(talkLabel({ phase: 'problem', detail: 'Set the server address in Settings first.' }, 'en')).toBe(
      'Problem. Set the server address in Settings first.',
    )
  })
})

describe('contrast (WCAG AAA: 7:1)', () => {
  it('matches the WCAG formula', () => {
    expect(contrastRatio('#000000', '#ffffff')).toBeCloseTo(21, 5)
    expect(contrastRatio('#777777', '#777777')).toBeCloseTo(1, 5)
  })

  it('black text on every state colour is at least 7:1', () => {
    for (const phase of ['ready', 'listening', 'thinking', 'speaking', 'problem'] as TalkPhase[]) {
      expect(contrastRatio(colors.onState, talkLook(phase, 'en').color)).toBeGreaterThanOrEqual(7)
    }
  })

  it('white and grey text on the dark background and panels are at least 7:1', () => {
    for (const text of [colors.text, colors.muted]) {
      expect(contrastRatio(text, colors.background)).toBeGreaterThanOrEqual(7)
      expect(contrastRatio(text, colors.panel)).toBeGreaterThanOrEqual(7)
    }
    expect(contrastRatio(colors.warn, colors.background)).toBeGreaterThanOrEqual(7)
    expect(contrastRatio(colors.problem, colors.background)).toBeGreaterThanOrEqual(7)
    expect(contrastRatio(colors.speaking, colors.background)).toBeGreaterThanOrEqual(7)
  })
})

describe('tap-to-talk settings', () => {
  it('defaults: 1.5 s of silence, normal level, 15 s at most', () => {
    expect(sanitize(null)).toMatchObject({ silenceMs: 1500, micLevel: 'normal', maxQuestionMs: 15_000 })
  })

  it('keeps only the choices Settings offers', () => {
    expect(sanitize({ silenceMs: 3000, micLevel: 'noisy', maxQuestionMs: 30_000 })).toMatchObject({
      silenceMs: 3000,
      micLevel: 'noisy',
      maxQuestionMs: 30_000,
    })
    expect(sanitize({ silenceMs: 50, micLevel: 'loud', maxQuestionMs: 600_000 })).toMatchObject({
      silenceMs: 1500,
      micLevel: 'normal',
      maxQuestionMs: 15_000,
    })
  })

  it('keeps the settings saved by 0.7 (no new fields yet)', () => {
    const old = { serverAddress: '192.168.40.101:8000', token: 't', quality: 0.7, questionLanguage: 'fr' }
    expect(sanitize(old)).toMatchObject({ ...old, silenceMs: 1500, micLevel: 'normal', maxQuestionMs: 15_000 })
  })
})

describe('live numbers for the Tests screen', () => {
  it('tells subscribers and keeps the other fields', () => {
    const seen: string[] = []
    const unsubscribe = subscribeLiveStats(() => seen.push(getLiveStats().lastQuestion ?? ''))
    setLiveStats({ config: 'Server: x' })
    setLiveStats({ lastQuestion: '“What is in front of me?” → answer heard 3.0 s' })
    unsubscribe()
    setLiveStats({ lastQuestion: 'after unsubscribe' })
    expect(seen).toEqual(['', '“What is in front of me?” → answer heard 3.0 s'])
    expect(getLiveStats().config).toBe('Server: x')
  })
})

declare const __dirname: string

describe('NativeWind styles', () => {
  // NativeWind drops a style written as a function of `pressed` when the component also has a
  // className: on the iPhone (0.8.0) the Ask area lost its colour and height and looked empty.
  it('no component uses a function style', () => {
    // Node's fs and path, typed by hand (the app has no Node types).
    const fs = require('fs') as {
      readdirSync: (dir: string, options: { withFileTypes: true }) => { name: string; isDirectory: () => boolean }[]
      readFileSync: (file: string, encoding: 'utf8') => string
    }
    const path = require('path') as { join: (...parts: string[]) => string }
    const root = path.join(__dirname, '..')
    const files: string[] = []
    const walk = (dir: string) => {
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = path.join(dir, entry.name)
        if (entry.isDirectory()) walk(full)
        else if (full.endsWith('.tsx')) files.push(full)
      }
    }
    walk(root)
    expect(files.length).toBeGreaterThan(3)
    const offenders = files.filter((file) => /style=\{\s*\(\s*\{/.test(fs.readFileSync(file, 'utf8')))
    expect(offenders).toEqual([])
  })
})

describe('settings from the dashboard (0.9.0)', () => {
  const { applyChanges, reportOf } = require('./remoteSettings') as typeof import('./remoteSettings')
  const { DEFAULT_SETTINGS } = require('./settings') as typeof import('./settings')
  const current = { ...DEFAULT_SETTINGS, serverAddress: '192.168.1.66:8000', token: 'secret' }

  it('reports the settings without the server address or the token', () => {
    const report = reportOf(current) as Record<string, unknown>
    expect(report.token).toBeUndefined()
    expect(report.serverAddress).toBeUndefined()
    expect(report).toMatchObject({ silenceMs: 1500, voiceEnabled: true, speechRate: 1, speechVolume: 1 })
  })

  it('applies accepted changes and keeps the rest', () => {
    const result = applyChanges(current, { silenceMs: 3000, voiceEnabled: false, speechRate: 1.25 })
    expect(result.ok).toBe(true)
    if (result.ok) {
      expect(result.settings).toMatchObject({ silenceMs: 3000, voiceEnabled: false, speechRate: 1.25, token: 'secret' })
    }
  })

  it('refuses the token, the address, unknown keys and values the app would not keep', () => {
    expect(applyChanges(current, { token: 'x' })).toEqual({ ok: false, error: 'token cannot be changed remotely' })
    expect(applyChanges(current, { serverAddress: 'evil' }).ok).toBe(false)
    expect(applyChanges(current, { silenceMs: 1234 }).ok).toBe(false)
    expect(applyChanges(current, { speechVolume: 3 }).ok).toBe(false)
    expect(applyChanges(current, {}).ok).toBe(false)
    expect(applyChanges(current, null).ok).toBe(false)
  })

  it('old saved settings get the voice defaults', () => {
    const { sanitize } = require('./settings') as typeof import('./settings')
    expect(sanitize({ serverAddress: 'x' })).toMatchObject({ voiceEnabled: true, speechRate: 1, speechVolume: 1 })
    expect(sanitize({ speechRate: 9, speechVolume: -1 })).toMatchObject({ speechRate: 2, speechVolume: 0 })
  })
})

describe('emergency contact (0.9.2)', () => {
  it('keeps the keeper on the phone only: never in the dashboard report', () => {
    const { reportOf } = require('./remoteSettings') as typeof import('./remoteSettings')
    const { sanitize } = require('./settings') as typeof import('./settings')
    const settings = sanitize({ keeperName: 'Maya', keeperPhone: '+961 70 123 456' })
    expect(settings).toMatchObject({ keeperName: 'Maya', keeperPhone: '+96170123456' })
    const report = reportOf(settings) as Record<string, unknown>
    expect(report.keeperName).toBeUndefined()
    expect(report.keeperPhone).toBeUndefined()
    expect(sanitize({ keeperPhone: 'abc' }).keeperPhone).toBe('')
  })
})
