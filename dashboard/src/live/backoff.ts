// Same schedule as the phone app (mobile/src/lib/protocol.ts).
// Reconnect delays: 1, 2, 4, 8, then 10 s at most.
const STEPS_MS = [1000, 2000, 4000, 8000] as const
export const MAX_BACKOFF_MS = 10_000

export function backoffDelay(attempt: number): number {
  return STEPS_MS[attempt] ?? MAX_BACKOFF_MS
}
