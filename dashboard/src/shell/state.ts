// Pure helpers for the header and panels: what each state is called and its tone. Tested in
// state.test.ts; the tone picks a colour, the text always says it in words.
import type { StreamSnapshot } from '../status/events.ts'

export type Tone = 'ok' | 'warn' | 'bad' | 'idle'

/** The phone's stream in a few words. */
export function streamState(stream: StreamSnapshot | null, eventsConnected: boolean): { text: string; tone: Tone } {
  if (!eventsConnected) return { text: 'Server offline', tone: 'bad' }
  if (!stream?.live) return { text: 'No phone', tone: 'idle' }
  if (stream.stalled) return { text: 'Stalled', tone: 'warn' }
  return { text: `Phone live ${stream.fps.toFixed(1)} fps`, tone: 'ok' }
}

/** The live privacy filter: on, unavailable (pictures withheld), or idle with no phone. */
export function privacyState(stream: StreamSnapshot | null): { text: string; tone: Tone } {
  if (!stream?.live) return { text: 'Privacy filter idle', tone: 'idle' }
  if (stream.privacy_filter === 'unavailable') return { text: 'Privacy filter unavailable', tone: 'bad' }
  return { text: 'Privacy filter on', tone: 'ok' }
}

/** "4 min 05 s" / "35 s" for a countdown. */
export function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  if (s < 60) return `${s} s`
  return `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, '0')} s`
}

/** Which page the URL hash points to. */
export function pageFromHash(hash: string): 'control' | 'evaluation' {
  return hash.replace(/^#\/?/, '').startsWith('evaluation') ? 'evaluation' : 'control'
}
