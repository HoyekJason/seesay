// The phone's settings (GET/PUT /api/phone/settings) and SOS alerts (/api/sos), 0.9.0.
// Pure helpers are tested in phone.test.ts.

export interface PhoneSettings {
  questionLanguage?: 'auto' | 'en' | 'fr' | 'ar'
  pictureSize?: string
  quality?: number
  skipProcessing?: boolean
  silenceMs?: number
  micLevel?: 'quiet' | 'normal' | 'noisy'
  maxQuestionMs?: number
  voiceEnabled?: boolean
  speechRate?: number
  speechVolume?: number
  obstacleWarnings?: boolean
  /** 0.13.2: Arabic answers and messages in Modern Standard Arabic or Lebanese. */
  arabicStyle?: 'standard' | 'lebanese'
}

export interface PhoneSettingsState {
  connected: boolean
  settings: PhoneSettings | null
  reported_at: string | null
}

export async function fetchPhoneSettings(fetchImpl: typeof fetch = fetch): Promise<PhoneSettingsState> {
  const res = await fetchImpl('/api/phone/settings', { headers: { Accept: 'application/json' } })
  if (!res.ok) throw new Error(`Server answered ${res.status}`)
  return (await res.json()) as PhoneSettingsState
}

/** Send changes; resolves with the settings the phone confirmed, or throws the server's reason. */
export async function changePhoneSettings(
  changes: PhoneSettings,
  fetchImpl: typeof fetch = fetch,
): Promise<PhoneSettingsState> {
  const res = await fetchImpl('/api/phone/settings', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({ changes }),
  })
  if (!res.ok) {
    let detail = `Server answered ${res.status}`
    try {
      const body = (await res.json()) as { detail?: unknown }
      if (typeof body.detail === 'string') detail = body.detail
    } catch {
      // not JSON
    }
    throw new Error(detail)
  }
  return (await res.json()) as PhoneSettingsState
}

export interface SosAlert {
  id: string
  raised_at: string
  session_id: string | null
  frame_id: string | null
  frame_age_s: number | null
  seen_at: string | null
}

export async function fetchActiveSos(fetchImpl: typeof fetch = fetch): Promise<SosAlert[]> {
  const res = await fetchImpl('/api/sos', { headers: { Accept: 'application/json' } })
  if (!res.ok) throw new Error(`Server answered ${res.status}`)
  return ((await res.json()) as { items?: SosAlert[] }).items ?? []
}

export async function markSosSeen(id: string, fetchImpl: typeof fetch = fetch): Promise<void> {
  const res = await fetchImpl(`/api/sos/${encodeURIComponent(id)}/seen`, { method: 'POST' })
  if (!res.ok && res.status !== 404) throw new Error(`Server answered ${res.status}`)
}

/** Apply an `sos.raised` / `sos.seen` event to the list of active alerts (newest first). */
export function applySosEvent(active: SosAlert[], event: { type: string; [key: string]: unknown }): SosAlert[] {
  if (event.type === 'sos.raised' && typeof event.id === 'string') {
    const alert: SosAlert = {
      id: event.id,
      raised_at: String(event.raised_at ?? event.at ?? new Date().toISOString()),
      session_id: typeof event.session_id === 'string' ? event.session_id : null,
      frame_id: typeof event.frame_id === 'string' ? event.frame_id : null,
      frame_age_s: typeof event.frame_age_s === 'number' ? event.frame_age_s : null,
      seen_at: null,
    }
    return [alert, ...active.filter((a) => a.id !== alert.id)]
  }
  if (event.type === 'sos.seen' && typeof event.id === 'string') return active.filter((a) => a.id !== event.id)
  return active
}

export interface ObstacleWarning {
  at: string
  label: string
  reason: 'close' | 'approaching'
  area: number
  growth: number | null
  phrases: Record<string, string>
  /** 0.13.0: 'keyframe' for doors / stairs / poles found by YOLO-World, with the keyframe's age. */
  source?: 'keyframe'
  age_s?: number
}

export async function fetchRecentObstacles(fetchImpl: typeof fetch = fetch): Promise<ObstacleWarning[]> {
  const res = await fetchImpl('/api/obstacles/recent', { headers: { Accept: 'application/json' } })
  if (!res.ok) throw new Error(`Server answered ${res.status}`)
  return ((await res.json()) as { items?: ObstacleWarning[] }).items ?? []
}

/** Add an `obstacle.warning` event to the list (newest first, at most `max`). */
export function addObstacle(
  list: ObstacleWarning[],
  event: { type: string; [key: string]: unknown },
  max = 10,
): ObstacleWarning[] {
  if (event.type !== 'obstacle.warning' || typeof event.label !== 'string') return list
  const item: ObstacleWarning = {
    at: String(event.at ?? new Date().toISOString()),
    label: event.label,
    reason: event.reason === 'approaching' ? 'approaching' : 'close',
    area: typeof event.area === 'number' ? event.area : 0,
    growth: typeof event.growth === 'number' ? event.growth : null,
    phrases: (event.phrases as Record<string, string> | undefined) ?? {},
    ...(event.source === 'keyframe'
      ? { source: 'keyframe' as const, age_s: typeof event.age_s === 'number' ? event.age_s : undefined }
      : {}),
  }
  return [item, ...list].slice(0, max)
}

export const RATE_LABEL: Record<number, string> = { 0.75: 'Slow', 1: 'Normal', 1.25: 'Fast', 1.5: 'Faster' }

/** The phone's settings as label / value rows for the panel. */
export function describePhoneSettings(s: PhoneSettings): [string, string][] {
  const ms = (v?: number) => (v == null ? '?' : `${v / 1000} s`)
  return [
    ['Language', s.questionLanguage === 'auto' ? 'Detect' : (s.questionLanguage ?? '?')],
    ['Picture', `${s.pictureSize || 'camera default'} · quality ${s.quality != null ? Math.round(s.quality * 100) : '?'} %`],
    ['Silence ends a question after', ms(s.silenceMs)],
    ['Microphone level', s.micLevel ?? '?'],
    ['Longest question', ms(s.maxQuestionMs)],
    ['Voice', s.voiceEnabled === false ? 'off (VoiceOver reads the answers)' : 'on'],
    ['Speech rate', s.speechRate != null ? (RATE_LABEL[s.speechRate] ?? `${s.speechRate}×`) : '?'],
    ['Volume', s.speechVolume != null ? `${Math.round(s.speechVolume * 100)} %` : '?'],
    ['Obstacle warnings', s.obstacleWarnings === false ? 'off' : 'on'],
    ['Arabic style', s.arabicStyle === 'lebanese' ? 'Lebanese' : 'Standard'],
  ]
}
