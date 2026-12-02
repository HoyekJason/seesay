// Voice questions: record with expo-audio (AAC in .m4a, mono, 16 kHz, 32 kbit/s — small and
// exactly what Whisper needs), send to POST /api/questions as multipart, speak the answer with
// expo-speech in the answer's language, then report the phone's own timings
// (POST /api/questions/{answer_id}/timings) so the whole chain can be measured.
//
// The audio file is only sent to our own server; the app does not keep it.
import { AudioQuality, IOSOutputFormat, type RecordingOptions } from 'expo-audio'
import { File } from 'expo-file-system'
import { authHeaders, type ServerUrls } from './server'
import type { QuestionLanguage } from './settings'
import type { SpeechEnd } from './answerAudio'
import type { WarningLogEntry } from './phoneLog'

export const RECORDING_OPTIONS: RecordingOptions = {
  extension: '.m4a',
  sampleRate: 16000,
  numberOfChannels: 1,
  bitRate: 32000,
  // The level is read while listening to find the end of the question (lib/silence.ts).
  isMeteringEnabled: true,
  android: { outputFormat: 'mpeg4', audioEncoder: 'aac' },
  ios: {
    outputFormat: IOSOutputFormat.MPEG4AAC,
    audioQuality: AudioQuality.MEDIUM,
    linearPCMBitDepth: 16,
    linearPCMIsBigEndian: false,
    linearPCMIsFloat: false,
  },
  web: { mimeType: 'audio/webm', bitsPerSecond: 32000 },
}

/** Shorter than this: probably a quick tap-tap. Still sent (since 0.9.3), so the answer
 * ("I didn't catch that") comes in the same voice as every answer; if the server cannot read
 * so short a recording, the phone says "I didn't hear anything" itself. */
export const MIN_RECORDING_MS = 400
/** No answer this long after sending: a soft "thinking" tone repeats until it arrives. */
export const THINKING_AFTER_MS = 1500
export const THINKING_EVERY_MS = 1200

/** The server refuses longer audio (QUESTION_MAX_AUDIO_S). The app's own limit is a setting
 * (10–30 s, default 15 s) and never goes above this. */
export const MAX_RECORDING_MS = 30_000

export interface AnswerResponse {
  answer_id: string
  question: string
  language: string
  intent: 'now' | 'past' | 'repeat' | 'none'
  answer: string
  uncertain: boolean
  status: string
  latency_ms: Record<string, number>
  /** 0.9.1: the answer spoken by ElevenLabs (MP3, base64) when asked for and available. */
  voice?: 'elevenlabs' | 'device'
  voice_note?: string | null
  audio_base64?: string | null
}

/** Language of the app's spoken and announced messages (0.12.0: Arabic too). */
export type AppLanguage = 'en' | 'fr' | 'ar'
/** The wording of those messages: Arabic in the Lebanese style is 'ar-lb' (0.13.2). */
export type Wording = AppLanguage | 'ar-lb'

export function wording(language: AppLanguage, arabicStyle: string | undefined): Wording {
  return language === 'ar' && arabicStyle === 'lebanese' ? 'ar-lb' : language
}

/** BCP 47 voice for expo-speech (Arabic: the iPhone's Arabic voice, e.g. Majed). */
export function speechLanguage(language: string): string {
  return language === 'fr' ? 'fr-FR' : language === 'ar' ? 'ar-SA' : 'en-US'
}

/** Language of the app's own messages ("I didn't catch that") — English unless set to French
 * or Arabic. Screen labels stay English / French; only what is spoken or announced is Arabic. */
export function appLanguage(setting: QuestionLanguage): AppLanguage {
  return setting === 'fr' ? 'fr' : setting === 'ar' ? 'ar' : 'en'
}

const MESSAGES = {
  en: {
    listening: 'Listening.',
    nothingHeard: "I didn't hear anything.",
    stillThinking: 'Still thinking.',
    stopped: 'Stopped.',
    sending: 'Sending your question.',
    failed: 'The question could not be sent.',
    noServer: 'Set the server address in Settings first.',
    noMic: 'The app needs the microphone to hear your question.',
    thinking: 'Thinking.',
  },
  fr: {
    listening: 'Je vous écoute.',
    nothingHeard: 'Je n’ai rien entendu.',
    stillThinking: 'Je réfléchis encore.',
    stopped: 'Arrêté.',
    sending: 'J’envoie votre question.',
    failed: 'La question n’a pas pu être envoyée.',
    noServer: 'Indiquez d’abord l’adresse du serveur dans les réglages.',
    noMic: 'L’application a besoin du micro pour entendre votre question.',
    thinking: 'Je réfléchis.',
  },
  ar: {
    listening: 'أستمع إليك.',
    nothingHeard: 'لم أسمع شيئًا.',
    stillThinking: 'ما زلت أفكر.',
    stopped: 'توقفت.',
    sending: 'أرسل سؤالك.',
    failed: 'تعذّر إرسال السؤال.',
    noServer: 'أدخل أولًا عنوان الخادم في الإعدادات.',
    noMic: 'يحتاج التطبيق إلى الميكروفون ليسمع سؤالك.',
    thinking: 'أفكر.',
  },
  'ar-lb': {
    listening: 'عم إسمعك.',
    nothingHeard: 'ما سمعت شي.',
    stillThinking: 'بعدني عم فكّر.',
    stopped: 'وقّفت.',
    sending: 'عم إبعت سؤالك.',
    failed: 'ما قدرت إبعت السؤال.',
    noServer: 'حط عنوان السيرفر بالإعدادات أول.',
    noMic: 'التطبيق بدو الميكروفون ليسمع سؤالك.',
    thinking: 'عم فكّر.',
  },
} as const

export type MessageKey = keyof (typeof MESSAGES)['en']

export function message(key: MessageKey, language: Wording): string {
  return MESSAGES[language][key]
}

export interface QuestionFields {
  uri: string
  sessionId: string | null
  language: QuestionLanguage
  /** Ask the server for the ElevenLabs voice (0.9.1); off when the app's voice is off. */
  tts?: boolean
}

/** The multipart body: the recording plus the language hints. */
export function questionForm(fields: QuestionFields, FormDataImpl: typeof FormData = FormData): FormData {
  const form = new FormDataImpl()
  // Expo SDK 58 replaces the global fetch with expo/fetch, whose FormData only accepts strings
  // and Blob-like parts with bytes(). React Native's {uri, name, type} object is rejected
  // ("Unsupported FormDataPart implementation"). An expo-file-system File is the documented
  // way: it implements Blob, and its name becomes the part's filename.
  form.append('audio', new File(fields.uri))
  if (fields.sessionId) form.append('session_id', fields.sessionId)
  if (fields.language !== 'auto') form.append('lang', fields.language) // else Whisper detects
  form.append('app_lang', appLanguage(fields.language))
  if (fields.tts) form.append('tts', '1')
  return form
}

export async function askByVoice(
  urls: ServerUrls,
  token: string,
  fields: QuestionFields,
  fetchImpl: typeof fetch = fetch,
): Promise<AnswerResponse> {
  const response = await fetchImpl(`${urls.http}/api/questions`, {
    method: 'POST',
    headers: { Accept: 'application/json', ...authHeaders(token) },
    body: questionForm(fields),
  })
  if (!response.ok) {
    let detail = `server answered ${response.status}`
    try {
      const body = (await response.json()) as { detail?: unknown }
      if (typeof body.detail === 'string') detail = body.detail
    } catch {
      // not JSON
    }
    throw new Error(detail)
  }
  return (await response.json()) as AnswerResponse
}

/** Moments on the phone (Date.now() values) for one question. */
export interface Marks {
  stopPressed: number
  fileReady?: number
  requestSent?: number
  responseReceived?: number
  speechStarted?: number
  speechDone?: number
  audioBytes?: number
  /** Playback log (0.13.4): why the answer stopped and what the player reported. */
  speechEnd?: SpeechEnd
  audioS?: number
  audioPositionS?: number
  iosPaused?: boolean
}

export interface ClientTimings {
  stop_to_file_ms?: number
  upload_ms?: number
  response_to_speech_ms?: number
  speech_ms?: number
  stop_to_speech_ms?: number
  audio_bytes?: number
  speech_end?: SpeechEnd
  audio_s?: number
  audio_position_s?: number
  ios_paused?: boolean
  warnings?: WarningLogEntry[]
}

const round1 = (s?: number): number | undefined => (s === undefined ? undefined : Math.round(s * 10) / 10)

const gap = (from?: number, to?: number): number | undefined =>
  from !== undefined && to !== undefined && to >= from ? to - from : undefined

/** What the phone measured: from the end of the question (tap or silence) to hearing the answer. */
export function clientTimings(marks: Marks): ClientTimings {
  const timings: ClientTimings = {
    stop_to_file_ms: gap(marks.stopPressed, marks.fileReady),
    upload_ms: gap(marks.requestSent, marks.responseReceived),
    response_to_speech_ms: gap(marks.responseReceived, marks.speechStarted),
    speech_ms: gap(marks.speechStarted, marks.speechDone),
    stop_to_speech_ms: gap(marks.stopPressed, marks.speechStarted),
    audio_bytes: marks.audioBytes,
    speech_end: marks.speechEnd,
    audio_s: round1(marks.audioS),
    audio_position_s: round1(marks.audioPositionS),
    ios_paused: marks.iosPaused,
  }
  return Object.fromEntries(Object.entries(timings).filter(([, v]) => v !== undefined)) as ClientTimings
}

/** One line for the Tests screen: "answer heard 3.4 s after the question ended (…)". */
export function describeTimings(timings: ClientTimings): string {
  const s = (ms?: number) => (ms === undefined ? '?' : (ms / 1000).toFixed(1))
  return `answer heard ${s(timings.stop_to_speech_ms)} s after the question ended (server round trip ${s(timings.upload_ms)} s)`
}

export async function sendTimings(
  urls: ServerUrls,
  token: string,
  answerId: string,
  timings: ClientTimings,
  fetchImpl: typeof fetch = fetch,
): Promise<void> {
  await fetchImpl(`${urls.http}/api/questions/${answerId}/timings`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...authHeaders(token) },
    body: JSON.stringify(timings),
  })
}

/** What the thinking tone needs from a sound player (expo-audio's AudioPlayer). */
export interface TonePlayer {
  seekTo(seconds: number): Promise<void>
  play(): void
  pause(): void
}

/** The longest a thinking tick waits for its rewind before playing anyway. */
export const TONE_SEEK_MAX_MS = 300

export interface ThinkingTone {
  /** Stops the timers, waits for a tick that is under way (it then stays silent) and pauses
   * the sound. After it resolves the tone cannot start again. */
  stop(): Promise<void>
}

/**
 * The soft "thinking" tone, made safe against the answer arriving in the middle of a tick: a
 * tick first rewinds the sound (asynchronous) and only then plays it, so a tick that was
 * already rewinding when stop() was called would otherwise start the tone right on top of the
 * answer being spoken — on iOS that can cut the speech after a word or two.
 */
export function startThinkingTone(
  player: TonePlayer,
  onFirst: () => void,
  timers: Pick<typeof globalThis, 'setTimeout' | 'clearTimeout' | 'setInterval' | 'clearInterval'> = globalThis,
  /** Before the first tick (0.13.4): the playback audio mode again — a warning phrase stopped
   * just before the question could leave the session where the tone was not heard. */
  prepare?: () => Promise<void>,
): ThinkingTone {
  let stopped = false
  let prepared = prepare === undefined
  let pending: Promise<void> = Promise.resolve()
  const tick = () => {
    if (stopped) return
    pending = (async () => {
      if (!prepared) {
        prepared = true
        try {
          await Promise.race([prepare!(), new Promise<void>((resolve) => timers.setTimeout(resolve, TONE_SEEK_MAX_MS))])
        } catch {
          // still try to play
        }
        if (stopped) return
      }
      try {
        // A rewind that never reports back must not keep the tone silent (0.13.4): at most
        // TONE_SEEK_MAX_MS, then play anyway.
        await Promise.race([
          player.seekTo(0),
          new Promise<void>((resolve) => timers.setTimeout(resolve, TONE_SEEK_MAX_MS)),
        ])
      } catch {
        // no rewind: still try to play
      }
      if (!stopped) player.play()
    })()
  }
  const stopTimers = startThinking(tick, onFirst, timers)
  return {
    async stop() {
      stopped = true
      stopTimers()
      await pending
      try {
        player.pause()
      } catch {
        // already stopped
      }
    },
  }
}

export interface SpeakSteps {
  /** Stop the thinking tone (and any other cue sound). */
  stopTone: () => Promise<void> | void
  /** Make sure the microphone is no longer recording. */
  stopRecording: () => Promise<void> | void
  /** Recording off in the audio session (else iOS plays through the earpiece), play in silent mode. */
  setAudioMode: () => Promise<void> | void
  speak: () => void
}

/**
 * Speak an answer only once nothing else can touch the audio: stop the tone → recording off →
 * audio mode set → speak, each step finished before the next. A step that fails does not
 * block the answer from being spoken.
 */
export async function speakInOrder(steps: SpeakSteps): Promise<void> {
  for (const step of [steps.stopTone, steps.stopRecording, steps.setAudioMode]) {
    try {
      await step()
    } catch {
      // keep going: the answer must still be spoken
    }
  }
  steps.speak()
}

/**
 * The waiting cue: nothing for THINKING_AFTER_MS, then `onFirst` once (VoiceOver: "Thinking")
 * and `onTick` right away and every THINKING_EVERY_MS until the returned stop function is
 * called (answer arrived or failed).
 */
export function startThinking(
  onTick: () => void,
  onFirst: () => void,
  timers: Pick<typeof globalThis, 'setTimeout' | 'clearTimeout' | 'setInterval' | 'clearInterval'> = globalThis,
): () => void {
  let interval: ReturnType<typeof setInterval> | null = null
  const timeout = timers.setTimeout(() => {
    onFirst()
    onTick()
    interval = timers.setInterval(onTick, THINKING_EVERY_MS)
  }, THINKING_AFTER_MS)
  return () => {
    timers.clearTimeout(timeout)
    if (interval !== null) timers.clearInterval(interval)
  }
}
