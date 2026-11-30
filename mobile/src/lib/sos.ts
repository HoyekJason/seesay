// SOS from the phone (0.9.2). A long press on the Ask area starts a 3-second spoken countdown
// ("SOS in 3 … 2 … 1"); a tap cancels it. Then the alert is sent to the server (POST /api/sos,
// which shows a red banner with an alarm on every dashboard) and the app offers to call the
// keeper's number from Settings. Sending never blocks the call offer: when the server cannot be
// reached the app says so and still offers the call.
//
// No React and no Expo imports: timers and fetch are passed in, so the rules are unit-tested.
import { authHeaders, type ServerUrls } from './server'

export const SOS_COUNTDOWN_S = 3
/** A long press this long starts the countdown (short enough to find, long enough not to slip). */
export const SOS_LONG_PRESS_MS = 1200

export interface Countdown {
  cancel(): void
}

/**
 * Calls onTick(3), onTick(2), onTick(1) one second apart, then onFire() one second after the
 * last tick — unless cancel() was called.
 */
export function startCountdown(
  onTick: (secondsLeft: number) => void,
  onFire: () => void,
  seconds: number = SOS_COUNTDOWN_S,
  timers: Pick<typeof globalThis, 'setTimeout' | 'clearTimeout'> = globalThis,
): Countdown {
  let cancelled = false
  let timer: ReturnType<typeof setTimeout> | undefined
  const step = (left: number) => {
    if (cancelled) return
    if (left === 0) {
      onFire()
      return
    }
    onTick(left)
    timer = timers.setTimeout(() => step(left - 1), 1000)
  }
  step(seconds)
  return {
    cancel() {
      cancelled = true
      if (timer !== undefined) timers.clearTimeout(timer)
    },
  }
}

export type SosResult = { sent: true; at: string } | { sent: false; reason: string }

/** Raise the alert on the server; never throws (the call offer must still come). */
export async function sendSos(
  urls: ServerUrls | null,
  token: string,
  sessionId: string | null,
  fetchImpl: typeof fetch = fetch,
): Promise<SosResult> {
  if (!urls) return { sent: false, reason: 'no server address' }
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 5000)
  try {
    const response = await fetchImpl(`${urls.http}/api/sos`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json', ...authHeaders(token) },
      body: JSON.stringify(sessionId ? { session_id: sessionId } : {}),
      signal: controller.signal,
    })
    // An unknown session (server restarted) still deserves an alert: send it without one.
    if (response.status === 404 && sessionId) return sendSos(urls, token, null, fetchImpl)
    if (!response.ok) return { sent: false, reason: `server answered ${response.status}` }
    const body = (await response.json()) as { raised_at?: unknown }
    return { sent: true, at: typeof body.raised_at === 'string' ? body.raised_at : new Date().toISOString() }
  } catch (err) {
    return { sent: false, reason: err instanceof Error && err.name !== 'AbortError' ? err.message : 'no answer' }
  } finally {
    clearTimeout(timer)
  }
}

/** Keep only what a phone number may contain; empty when nothing usable is left. */
export function cleanPhoneNumber(value: unknown): string {
  if (typeof value !== 'string') return ''
  const kept = value.replace(/[^\d+]/g, '')
  const number = kept.startsWith('+') ? `+${kept.slice(1).replace(/\+/g, '')}` : kept.replace(/\+/g, '')
  return number.replace(/\D/g, '').length >= 3 ? number.slice(0, 20) : ''
}

/** The tel: link iOS opens with its own "Call?" confirmation; null without a number. */
export function telUrl(number: string): string | null {
  const clean = cleanPhoneNumber(number)
  return clean ? `tel:${clean}` : null
}

/** What is said after the countdown (en / fr). */
export function sosMessage(
  result: SosResult,
  keeperName: string,
  hasNumber: boolean,
  language: 'en' | 'fr' | 'ar' | 'ar-lb',
): string {
  if (language === 'ar-lb') {
    const whoLb = keeperName.trim() || 'الشخص'
    const sentLb = result.sent ? 'انبعت تنبيه الطوارئ.' : 'ما قدرت إبعت تنبيه الطوارئ.'
    return hasNumber ? `${sentLb} كبس على زر الاتصال لتتصل بـ ${whoLb}.` : `${sentLb} ما في رقم طوارئ بالإعدادات.`
  }
  if (language === 'ar') {
    const whoAr = keeperName.trim() || 'جهة الاتصال'
    const sentAr = result.sent ? 'أُرسل تنبيه الطوارئ.' : 'تعذّر إرسال تنبيه الطوارئ.'
    return hasNumber ? `${sentAr} المس زر الاتصال للاتصال بـ ${whoAr}.` : `${sentAr} لا يوجد رقم طوارئ في الإعدادات.`
  }
  const who = keeperName.trim() || (language === 'fr' ? 'votre contact' : 'your contact')
  if (language === 'fr') {
    const sent = result.sent ? 'Alerte SOS envoyée.' : "L'alerte SOS n'a pas pu être envoyée."
    return hasNumber ? `${sent} Touchez Appeler pour appeler ${who}.` : `${sent} Aucun numéro d'urgence dans les réglages.`
  }
  const sent = result.sent ? 'SOS alert sent.' : 'The SOS alert could not be sent.'
  return hasNumber ? `${sent} Tap Call to call ${who}.` : `${sent} No emergency number in Settings.`
}
