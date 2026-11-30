// The phone's settings as the app reports them over the stream (0.9.0), with controls to change
// them. A change is sent to the phone, which applies it at once and confirms; the panel then
// shows the confirmed values (from the `phone.settings` event every dashboard receives).
// Changing needs the access token only when the server has one (API_TOKEN).
import { useEffect, useState, type ReactNode } from 'react'
import { Smartphone } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Switch } from '@/components/ui/switch'
import {
  changePhoneSettings,
  describePhoneSettings,
  fetchPhoneSettings,
  RATE_LABEL,
  type PhoneSettings,
  type PhoneSettingsState,
} from '../api/phone.ts'
import type { EventStream } from '../status/events.ts'

const SILENCE = [1000, 1500, 2000, 3000]
const LONGEST = [10_000, 15_000, 20_000, 30_000]
const QUALITY = [0.3, 0.5, 0.7, 0.9]
const RATES = [0.75, 1, 1.25, 1.5]
const VOLUMES = [0.5, 0.75, 1]

function Choice<T extends string | number>({
  label,
  value,
  options,
  format,
  onChange,
  disabled,
}: {
  label: string
  value: T | undefined
  options: readonly T[]
  format: (option: T) => string
  onChange: (value: T) => void
  disabled: boolean
}) {
  const id = `phone-${label.replace(/\W+/g, '-').toLowerCase()}`
  return (
    <div className="flex items-center justify-between gap-2">
      <label htmlFor={id} className="text-sm text-muted-foreground">
        {label}
      </label>
      <select
        id={id}
        disabled={disabled}
        value={value === undefined ? '' : String(value)}
        onChange={(e) => {
          const option = options.find((o) => String(o) === e.target.value)
          if (option !== undefined) onChange(option)
        }}
        className="h-8 rounded-md border bg-background px-2 text-sm"
      >
        {value !== undefined && !options.includes(value) && <option value={String(value)}>{format(value)}</option>}
        {options.map((option) => (
          <option key={String(option)} value={String(option)}>
            {format(option)}
          </option>
        ))}
      </select>
    </div>
  )
}

export function PhoneSettingsPanel({ events }: { events: EventStream }) {
  const { subscribe, connected: eventsConnected } = events
  const [state, setState] = useState<PhoneSettingsState | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<{ text: string; ok: boolean } | null>(null)

  useEffect(() => {
    let cancelled = false
    fetchPhoneSettings()
      .then((loaded) => {
        if (!cancelled) setState(loaded)
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [eventsConnected])

  useEffect(
    () =>
      subscribe((event) => {
        if (event.type !== 'phone.settings') return
        setState((prev) => ({
          connected: event.connected === true,
          settings: (event.settings as PhoneSettings | null) ?? prev?.settings ?? null,
          reported_at: typeof event.at === 'string' ? event.at : (prev?.reported_at ?? null),
        }))
      }),
    [subscribe],
  )

  const change = async (changes: PhoneSettings) => {
    setBusy(true)
    setMessage(null)
    try {
      const confirmed = await changePhoneSettings(changes)
      setState(confirmed)
      setMessage({ text: 'Applied on the phone.', ok: true })
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : String(err), ok: false })
    } finally {
      setBusy(false)
    }
  }

  const s = state?.settings ?? null
  const disabled = busy || !state?.connected || !s
  let body: ReactNode
  if (!s) {
    body = <p className="text-muted-foreground">The phone has not reported its settings yet (it does when it streams).</p>
  } else {
    body = (
      <div className="space-y-2">
        <dl className="sr-only">
          {describePhoneSettings(s).map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
        <Choice
          label="Language"
          value={s.questionLanguage}
          options={['auto', 'en', 'fr', 'ar'] as const}
          format={(v) => ({ auto: 'Detect', en: 'English', fr: 'Français', ar: 'العربية' })[v]}
          onChange={(questionLanguage) => void change({ questionLanguage })}
          disabled={disabled}
        />
        <Choice
          label="Arabic style"
          value={s.arabicStyle ?? 'standard'}
          options={['standard', 'lebanese'] as const}
          format={(v) => ({ standard: 'Standard (فصحى)', lebanese: 'Lebanese (لبناني)' })[v]}
          onChange={(arabicStyle) => void change({ arabicStyle })}
          disabled={disabled}
        />
        <div className="flex items-center justify-between gap-2 text-sm">
          <span className="text-muted-foreground">Picture size</span>
          <span>{s.pictureSize || 'camera default'}</span>
        </div>
        <Choice
          label="Picture quality"
          value={s.quality}
          options={QUALITY}
          format={(v) => `${Math.round(v * 100)} %`}
          onChange={(quality) => void change({ quality })}
          disabled={disabled}
        />
        <Choice
          label="Silence ends a question"
          value={s.silenceMs}
          options={SILENCE}
          format={(v) => `${v / 1000} s`}
          onChange={(silenceMs) => void change({ silenceMs })}
          disabled={disabled}
        />
        <Choice
          label="Microphone level"
          value={s.micLevel}
          options={['quiet', 'normal', 'noisy'] as const}
          format={(v) => ({ quiet: 'Quiet place', normal: 'Normal', noisy: 'Noisy place' })[v]}
          onChange={(micLevel) => void change({ micLevel })}
          disabled={disabled}
        />
        <Choice
          label="Longest question"
          value={s.maxQuestionMs}
          options={LONGEST}
          format={(v) => `${v / 1000} s`}
          onChange={(maxQuestionMs) => void change({ maxQuestionMs })}
          disabled={disabled}
        />
        <label className="flex items-center justify-between gap-2 text-sm">
          <span className="text-muted-foreground">Speak the answers</span>
          <Switch
            aria-label="Speak the answers"
            checked={s.voiceEnabled !== false}
            disabled={disabled}
            onCheckedChange={(voiceEnabled) => void change({ voiceEnabled })}
          />
        </label>
        <label className="flex items-center justify-between gap-2 text-sm">
          <span className="text-muted-foreground">Obstacle warnings</span>
          <Switch
            aria-label="Obstacle warnings"
            checked={s.obstacleWarnings !== false}
            disabled={disabled}
            onCheckedChange={(obstacleWarnings) => void change({ obstacleWarnings })}
          />
        </label>
        <Choice
          label="Speech rate"
          value={s.speechRate}
          options={RATES}
          format={(v) => RATE_LABEL[v] ?? `${v}×`}
          onChange={(speechRate) => void change({ speechRate })}
          disabled={disabled}
        />
        <Choice
          label="Volume"
          value={s.speechVolume}
          options={VOLUMES}
          format={(v) => `${Math.round(v * 100)} %`}
          onChange={(speechVolume) => void change({ speechVolume })}
          disabled={disabled}
        />
      </div>
    )
  }

  return (
    <Card className="gap-3 py-4" aria-labelledby="phone-title">
      <CardHeader className="px-4">
        <CardTitle className="flex items-center gap-2 text-lg">
          <Smartphone className="size-5" aria-hidden />
          <h2 id="phone-title">Phone settings</h2>
          <Badge variant="outline" className={state?.connected ? 'text-ok' : 'text-muted-foreground'}>
            {state?.connected ? 'connected' : 'not connected'}
          </Badge>
        </CardTitle>
      </CardHeader>
      <CardContent className="px-4">
        {body}
        <p role="status" className={`mt-2 text-sm ${message?.ok ? 'text-ok' : 'text-bad'}`}>
          {busy ? 'Sending to the phone…' : (message?.text ?? '')}
        </p>
      </CardContent>
    </Card>
  )
}
