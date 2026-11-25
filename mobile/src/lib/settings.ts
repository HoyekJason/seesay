// App settings, kept on the phone with expo-secure-store (included in Expo Go). The access token
// is a secret, so everything goes into the secure store rather than plain storage.
import * as SecureStore from 'expo-secure-store'
import type { MicLevel } from './silence'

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
}

export const SILENCE_CHOICES_MS = [1000, 1500, 2000, 3000]
export const MAX_QUESTION_CHOICES_MS = [10_000, 15_000, 20_000, 30_000]
export const MIC_LEVELS: MicLevel[] = ['quiet', 'normal', 'noisy']

export type QuestionLanguage = 'auto' | 'en' | 'fr'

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
}

const KEY = 'describe.settings.v1'

/** A stored value is kept only if it is one of the choices Settings offers. */
function oneOf<T>(value: unknown, choices: readonly T[], fallback: T): T {
  return choices.includes(value as T) ? (value as T) : fallback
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
      raw.questionLanguage === 'en' || raw.questionLanguage === 'fr' ? raw.questionLanguage : 'auto',
    silenceMs: oneOf(raw.silenceMs, SILENCE_CHOICES_MS, DEFAULT_SETTINGS.silenceMs),
    micLevel: oneOf(raw.micLevel, MIC_LEVELS, DEFAULT_SETTINGS.micLevel),
    maxQuestionMs: oneOf(raw.maxQuestionMs, MAX_QUESTION_CHOICES_MS, DEFAULT_SETTINGS.maxQuestionMs),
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
