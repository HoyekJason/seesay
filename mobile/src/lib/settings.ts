// App settings, kept on the phone with expo-secure-store (included in Expo Go). The access token
// is a secret, so everything goes into the secure store rather than plain storage.
import * as SecureStore from 'expo-secure-store'
import type { MicLevel } from './silence'
import { cleanPhoneNumber } from './sos'

export interface Settings {
  /** As typed: LAN IP, hotspot IP or tunnel URL. */
  serverAddress: string
  /** Shared access token (backend API_TOKEN); empty when the backend has none. */
  token: string
  /** Camera picture size, e.g. "1280x720"; empty = the camera's default. */
  pictureSize: string
  /** JPEG quality 0.1 – 1. */
  quality: number
  /** Skip the camera's post-processing (faster; the server applies the rotation). */
  skipProcessing: boolean
  /** Language of spoken questions: 'auto' lets the server detect it (Whisper). */
  questionLanguage: QuestionLanguage
  /** Tap-to-talk: this much silence after speech ends the question (ms). */
  silenceMs: number
  /** Tap-to-talk: how loud the microphone must be to count as speech. */
  micLevel: MicLevel
  /** Tap-to-talk: the longest question (ms); it is sent when reached. */
  maxQuestionMs: number
  /** Speak the answers (off: VoiceOver reads them, the text is shown). */
  voiceEnabled: boolean
  /** expo-speech rate, 1 = normal (0.5 – 2). */
  speechRate: number
  /** expo-speech volume, 0 – 1. */
  speechVolume: number
  /** Obstacle warnings (0.11.0): say the server's short warnings (off: never). */
  obstacleWarnings: boolean
  /** Arabic style (0.13.2): answers and messages in Modern Standard Arabic or Lebanese. */
  arabicStyle: ArabicStyle
  /** SOS (0.9.2): who to call after an alert, and their number (never sent to the server). */
  keeperName: string
  keeperPhone: string
}

export const SILENCE_CHOICES_MS = [1000, 1500, 2000, 3000]
export const MAX_QUESTION_CHOICES_MS = [10_000, 15_000, 20_000, 30_000]
export const MIC_LEVELS: MicLevel[] = ['quiet', 'normal', 'noisy']
export const SPEECH_RATE_CHOICES = [0.75, 1, 1.25, 1.5]
export const SPEECH_VOLUME_CHOICES = [0.5, 0.75, 1]

export type QuestionLanguage = 'auto' | 'en' | 'fr' | 'ar'
export type ArabicStyle = 'standard' | 'lebanese'

export const DEFAULT_SETTINGS: Settings = {
  serverAddress: '',
  token: '',
  pictureSize: '1280x720',
  quality: 0.5,
  skipProcessing: false,
  questionLanguage: 'auto',
  silenceMs: 1500,
  micLevel: 'normal',
  maxQuestionMs: 15_000,
  voiceEnabled: true,
  speechRate: 1,
  speechVolume: 1,
  obstacleWarnings: true,
  arabicStyle: 'standard',
  keeperName: '',
  keeperPhone: '',
}

const KEY = 'describe.settings.v1'

/** A stored value is kept only if it is one of the choices Settings offers. */
function oneOf<T>(value: unknown, choices: readonly T[], fallback: T): T {
  return choices.includes(value as T) ? (value as T) : fallback
}

/** A number clamped to [min, max]; anything else gives the fallback. */
function within(value: unknown, min: number, max: number, fallback: number): number {
  return typeof value === 'number' && Number.isFinite(value) ? Math.min(max, Math.max(min, value)) : fallback
}

export function sanitize(value: unknown): Settings {
  const raw = (typeof value === 'object' && value !== null ? value : {}) as Partial<Record<keyof Settings, unknown>>
  const quality = typeof raw.quality === 'number' && Number.isFinite(raw.quality) ? raw.quality : DEFAULT_SETTINGS.quality
  return {
    serverAddress: typeof raw.serverAddress === 'string' ? raw.serverAddress : '',
    token: typeof raw.token === 'string' ? raw.token : '',
    pictureSize: typeof raw.pictureSize === 'string' ? raw.pictureSize : DEFAULT_SETTINGS.pictureSize,
    quality: Math.min(1, Math.max(0.1, quality)),
    skipProcessing: raw.skipProcessing === true,
    questionLanguage:
      raw.questionLanguage === 'en' || raw.questionLanguage === 'fr' || raw.questionLanguage === 'ar'
        ? raw.questionLanguage
        : 'auto',
    silenceMs: oneOf(raw.silenceMs, SILENCE_CHOICES_MS, DEFAULT_SETTINGS.silenceMs),
    micLevel: oneOf(raw.micLevel, MIC_LEVELS, DEFAULT_SETTINGS.micLevel),
    maxQuestionMs: oneOf(raw.maxQuestionMs, MAX_QUESTION_CHOICES_MS, DEFAULT_SETTINGS.maxQuestionMs),
    voiceEnabled: raw.voiceEnabled !== false,
    speechRate: within(raw.speechRate, 0.5, 2, DEFAULT_SETTINGS.speechRate),
    speechVolume: within(raw.speechVolume, 0, 1, DEFAULT_SETTINGS.speechVolume),
    obstacleWarnings: raw.obstacleWarnings !== false,
    arabicStyle: raw.arabicStyle === 'lebanese' ? 'lebanese' : 'standard',
    keeperName: typeof raw.keeperName === 'string' ? raw.keeperName.slice(0, 40) : '',
    keeperPhone: cleanPhoneNumber(raw.keeperPhone),
  }
}

export async function loadSettings(): Promise<Settings> {
  try {
    const text = await SecureStore.getItemAsync(KEY)
    return text ? sanitize(JSON.parse(text)) : DEFAULT_SETTINGS
  } catch {
    return DEFAULT_SETTINGS // unreadable store: start from defaults rather than crash
  }
}

const SIZES_KEY = 'describe.pictureSizes.v1'

/** Keep only plausible size names, without duplicates. */
export function sanitizeSizes(value: unknown): string[] {
  if (!Array.isArray(value)) return []
  const names = value.filter((item): item is string => typeof item === 'string' && item.length > 0 && item.length <= 32)
  return [...new Set(names)]
}

/**
 * The picture sizes this phone's camera reports (getAvailablePictureSizesAsync). The main
 * screen stores them once the camera is ready; Settings offers them instead of guessed names.
 */
export async function loadPictureSizes(): Promise<string[]> {
  try {
    const text = await SecureStore.getItemAsync(SIZES_KEY)
    return text ? sanitizeSizes(JSON.parse(text)) : []
  } catch {
    return []
  }
}

export async function savePictureSizes(sizes: string[]): Promise<void> {
  await SecureStore.setItemAsync(SIZES_KEY, JSON.stringify(sanitizeSizes(sizes)))
}

export async function saveSettings(settings: Settings): Promise<void> {
  await SecureStore.setItemAsync(KEY, JSON.stringify(sanitize(settings)))
}
