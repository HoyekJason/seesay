// The phone's playback log (0.13.4): what happened to each obstacle warning (said or dropped, and
// why), kept in memory and sent with the next answer's timings (POST /api/questions/{id}/timings)
// so it shows on the dashboard's question history. Logging only.

export interface WarningLogEntry {
  text: string
  outcome: string
  /** How long before the timings were sent (s). */
  ago_s: number
}

export const WARNING_LOG_MAX = 20

let entries: { text: string; outcome: string; at: number }[] = []

export function logWarning(text: string, outcome: string, now: number = Date.now()): void {
  entries.push({ text: text.slice(0, 80), outcome, at: now })
  if (entries.length > WARNING_LOG_MAX) entries = entries.slice(-WARNING_LOG_MAX)
}

/** Everything logged since the last call, oldest first; the log is emptied. */
export function takeWarningLog(now: number = Date.now()): WarningLogEntry[] {
  const out = entries.map((e) => ({
    text: e.text,
    outcome: e.outcome,
    ago_s: Math.max(0, Math.round((now - e.at) / 100) / 10),
  }))
  entries = []
  return out
}
