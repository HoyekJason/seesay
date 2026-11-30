// Settings changed from the dashboard (0.9.0). The server relays them over the stream's
// WebSocket (see backend/app/streaming/phone_settings.py); the app applies them at once, saves
// them and confirms with the settings it now uses. The server address and the access token are
// never reported and can never be changed remotely.
import { sanitize, type Settings } from './settings'

/** What the phone reports to the dashboard (no address, no token). */
export const REMOTE_KEYS = [
  'questionLanguage',
  'pictureSize',
  'quality',
  'skipProcessing',
  'silenceMs',
  'micLevel',
  'maxQuestionMs',
  'voiceEnabled',
  'speechRate',
  'speechVolume',
  'obstacleWarnings',
  'arabicStyle',
] as const

export type RemoteKey = (typeof REMOTE_KEYS)[number]

export function reportOf(settings: Settings): Pick<Settings, RemoteKey> {
  const report = {} as Record<RemoteKey, unknown>
  for (const key of REMOTE_KEYS) report[key] = settings[key]
  return report as Pick<Settings, RemoteKey>
}

export type ApplyResult = { ok: true; settings: Settings } | { ok: false; error: string }

/**
 * Apply the dashboard's changes. Refused as a whole when a key is not one the dashboard may
 * change, or a value is not one the app accepts (sanitize would replace it with the default).
 */
export function applyChanges(current: Settings, changes: unknown): ApplyResult {
  if (typeof changes !== 'object' || changes === null || Array.isArray(changes)) {
    return { ok: false, error: 'changes must be an object' }
  }
  const entries = Object.entries(changes as Record<string, unknown>)
  if (entries.length === 0) return { ok: false, error: 'no change given' }
  for (const [key] of entries) {
    if (!(REMOTE_KEYS as readonly string[]).includes(key)) return { ok: false, error: `${key} cannot be changed remotely` }
  }
  const next = sanitize({ ...current, ...(changes as object) })
  for (const [key, value] of entries) {
    if (next[key as RemoteKey] !== value) return { ok: false, error: `${key}: ${JSON.stringify(value)} is not accepted` }
  }
  return { ok: true, settings: next }
}
