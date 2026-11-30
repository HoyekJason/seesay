// Obstacle warnings (0.11.0). The server decides (a hazard close in the middle of the picture,
// or growing fast) and sends {type: 'obstacle.warning', label, reason, phrases: {en, fr, ar}}
// on the stream's WebSocket; the phrases already passed the server's safety filter. The phone
// only decides whether to say it now: never while a question is asked or answered, and only
// when Settings → Obstacle warnings is on.

export interface ObstacleWarning {
  type: 'obstacle.warning'
  label: string
  reason: 'close' | 'approaching'
  phrases: Record<string, string>
}

export interface WarnContext {
  enabled: boolean
  /** Listening, thinking or speaking an answer (talk.ts isBusy), or an SOS under way. */
  busy: boolean
  /** The app's language for its own messages. */
  language: string
}

/** The phrase to say now, or null (warnings off, an answer going on, nothing usable). */
export function warningToSay(warning: ObstacleWarning, context: WarnContext): string | null {
  if (!context.enabled || context.busy) return null
  // 'ar-lb' (Lebanese, 0.13.2) falls back to standard Arabic, then English
  const text =
    warning.phrases[context.language] ??
    (context.language === 'ar-lb' ? warning.phrases.ar : undefined) ??
    warning.phrases.en
  return typeof text === 'string' && text.trim() ? text.trim() : null
}

export function isObstacleWarning(value: unknown): value is ObstacleWarning {
  const v = value as Partial<ObstacleWarning> | null
  return (
    typeof v === 'object' &&
    v !== null &&
    v.type === 'obstacle.warning' &&
    typeof v.label === 'string' &&
    (v.reason === 'close' || v.reason === 'approaching') &&
    typeof v.phrases === 'object' &&
    v.phrases !== null
  )
}
