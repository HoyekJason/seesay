// SOS alerts (0.9.0): a large red banner across the top of every page with the time, how old the
// picture is and the newest stored frame (already face-blurred), plus a repeating alarm sound,
// until someone clicks "Seen" (then every dashboard hides it). Announced to screen readers.
// Browsers only play sound after the page has been clicked once; the banner works regardless.
import { useEffect, useState } from 'react'
import { Siren } from 'lucide-react'
import { applySosEvent, fetchActiveSos, markSosSeen, type SosAlert } from '../api/phone.ts'
import { formatDuration } from '../shell/state.ts'
import type { EventStream } from '../status/events.ts'

const ALARM_EVERY_MS = 2000

/** Two short high beeps with the Web Audio API (no sound file). */
function beep(): void {
  try {
    const AudioCtx = window.AudioContext
    const ctx = new AudioCtx()
    for (const [start, freq] of [
      [0, 880],
      [0.25, 1175],
    ] as const) {
      const osc = ctx.createOscillator()
      const gain = ctx.createGain()
      osc.frequency.value = freq
      gain.gain.value = 0.25
      osc.connect(gain).connect(ctx.destination)
      osc.start(ctx.currentTime + start)
      osc.stop(ctx.currentTime + start + 0.18)
    }
    window.setTimeout(() => void ctx.close(), 800)
  } catch {
    // no audio: the banner is still shown
  }
}

export function SosBanner({ events }: { events: EventStream }) {
  const { subscribe, connected } = events
  const [alerts, setAlerts] = useState<SosAlert[]>([])
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    fetchActiveSos()
      .then((items) => {
        if (!cancelled) setAlerts(items)
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [connected])

  useEffect(() => subscribe((event) => setAlerts((prev) => applySosEvent(prev, event))), [subscribe])

  const active = alerts.length > 0
  useEffect(() => {
    if (!active) return
    beep()
    const id = window.setInterval(beep, ALARM_EVERY_MS)
    return () => window.clearInterval(id)
  }, [active])

  const alert = alerts[0]
  if (!alert) return null
  const seen = async () => {
    try {
      await markSosSeen(alert.id)
      setAlerts((prev) => prev.filter((a) => a.id !== alert.id))
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
  }
  const time = new Date(alert.raised_at).toLocaleTimeString()
  return (
    <section
      role="alert"
      aria-labelledby="sos-title"
      className="sticky top-0 z-40 flex flex-wrap items-center gap-4 border-b-4 border-white bg-sos p-4 text-sos-foreground"
    >
      <Siren className="size-12 shrink-0" aria-hidden />
      <div className="min-w-0 flex-1">
        <h2 id="sos-title" className="text-3xl font-extrabold">
          SOS at {time}
        </h2>
        <p className="text-lg">
          The user asked for help.
          {alert.frame_age_s != null ? ` Newest picture taken ${formatDuration(alert.frame_age_s)} before the alert.` : ' No stored picture.'}
          {alerts.length > 1 ? ` ${alerts.length - 1} more alert(s) waiting.` : ''}
        </p>
        {error && <p className="font-semibold">Could not mark it as seen: {error}</p>}
      </div>
      {alert.frame_id && (
        <img
          src={`/api/frames/${alert.frame_id}/image`}
          alt="Newest stored picture when the alert was raised, faces blurred"
          className="h-40 rounded-md border-2 border-white object-contain"
          onError={(e) => {
            e.currentTarget.hidden = true // deleted by retention since
          }}
        />
      )}
      <button
        type="button"
        onClick={() => void seen()}
        className="rounded-lg border-2 border-white bg-white px-6 py-3 text-xl font-bold text-[#b91c1c] hover:bg-white/90"
      >
        Seen
      </button>
    </section>
  )
}
