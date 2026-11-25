// When to stop listening: the end of a spoken question is found from the microphone level
// (expo-audio metering: AVAudioRecorder.averagePower on iOS, dBFS from -160 to 0).
//
// - Speech is any level at or above `levelDb`. After speech was heard, `silenceMs` below it
//   ends the question ('silence': it is sent).
// - No speech at all within `noSpeechMs` (5 s) ends listening without sending ('no-speech').
// - `maxMs` is the longest question ('limit': it is sent).
// - The first `ignoreFirstMs` are not judged: the rising tone that opens listening must not
//   count as speech.
// - If the phone never reports a level, only the limit (and the user's tap) stop listening.
//
// Pure logic, no timers: the caller polls the recorder and passes the elapsed time and level.

export type MicLevel = 'quiet' | 'normal' | 'noisy'

/** The level (dBFS) that counts as speech, per Settings choice. Tune with the Tests meter. */
export const MIC_LEVEL_DB: Record<MicLevel, number> = {
  quiet: -45,
  normal: -40,
  noisy: -30,
}

export const NO_SPEECH_MS = 5000
export const IGNORE_FIRST_MS = 300
/** How often the recorder's level is read while listening. */
export const METER_EVERY_MS = 100

export interface SilenceOptions {
  silenceMs: number
  levelDb: number
  maxMs: number
  noSpeechMs?: number
  ignoreFirstMs?: number
}

export type SilenceVerdict = 'keep' | 'silence' | 'limit' | 'no-speech'

export interface SilenceDetector {
  /** `elapsedMs` since recording started; `level` undefined when the phone gave none. */
  update(elapsedMs: number, level: number | undefined): SilenceVerdict
  readonly heardSpeech: boolean
}

export function createSilenceDetector(options: SilenceOptions): SilenceDetector {
  const noSpeechMs = options.noSpeechMs ?? NO_SPEECH_MS
  const ignoreFirstMs = options.ignoreFirstMs ?? IGNORE_FIRST_MS
  let heardSpeech = false
  let meteringSeen = false
  let lastSpeechAt = 0

  return {
    get heardSpeech() {
      return heardSpeech
    },
    update(elapsedMs, level) {
      if (level !== undefined && Number.isFinite(level)) {
        meteringSeen = true
        if (elapsedMs >= ignoreFirstMs && level >= options.levelDb) {
          heardSpeech = true
          lastSpeechAt = elapsedMs
        }
      }
      if (elapsedMs >= options.maxMs) return 'limit'
      if (!meteringSeen) return 'keep'
      if (!heardSpeech) return elapsedMs >= noSpeechMs ? 'no-speech' : 'keep'
      return elapsedMs - lastSpeechAt >= options.silenceMs ? 'silence' : 'keep'
    },
  }
}

/** One line for the Tests meter: "-32 dB · speech" / "-55 dB · silence". */
export function describeLevel(level: number | undefined, levelDb: number): string {
  if (level === undefined || !Number.isFinite(level)) return 'no level reported'
  return `${Math.round(level)} dB · ${level >= levelDb ? 'speech' : 'silence'}`
}
