// App settings, kept on the phone with expo-secure-store (included in Expo Go). The access token
// is a secret, so everything goes into the secure store rather than plain storage.
import * as SecureStore from 'expo-secure-store'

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
}

export type QuestionLanguage = 'auto' | 'en' | 'fr'

export const DEFAULT_SETTINGS: Settings = {
  serverAddress: '',
  token: '',
  pictureSize: '1280x720',
  quality: 0.5,
  skipProcessing: false,
  questionLanguage: 'auto',
}

const KEY = 'describe.settings.v1'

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
