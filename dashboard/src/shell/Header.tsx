// The control room's header: name, pages, and the state of everything at a glance — the phone's
// stream, Gemini requests today, the processing strategy and the live privacy filter — plus the
// theme and text-size switches. Each state is a word and an icon, never colour alone.
import type { ReactNode } from 'react'
import { Circle, Eye, EyeOff, Moon, Sun, Type } from 'lucide-react'
import { Switch } from '@/components/ui/switch'
import { cn } from '@/lib/utils'
import { geminiUsage, voiceUsage, type SystemStatus } from '../api/system.ts'
import type { StreamSnapshot } from '../status/events.ts'
import { privacyState, streamState, type Tone } from './state.ts'

export type Page = 'control' | 'evaluation'

const TONE_TEXT: Record<Tone, string> = {
  ok: 'text-ok',
  warn: 'text-warn',
  bad: 'text-bad',
  idle: 'text-muted-foreground',
}

function Chip({ tone, label, children }: { tone: Tone; label?: string; children: ReactNode }) {
  return (
    <li
      className={cn('flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-sm font-medium', TONE_TEXT[tone])}
      aria-label={label}
    >
      {children}
    </li>
  )
}

interface Props {
  page: Page
  status: SystemStatus | null
  stream: StreamSnapshot | null
  eventsConnected: boolean
  dark: boolean
  onDark: (dark: boolean) => void
  large: boolean
  onLarge: (large: boolean) => void
}

const PAGES: readonly [Page, string, string][] = [
  ['control', 'Control room', '#/'],
  ['evaluation', 'Evaluation', '#/evaluation'],
]

export function Header({ page, status, stream, eventsConnected, dark, onDark, large, onLarge }: Props) {
  const live = streamState(stream, eventsConnected)
  const privacy = privacyState(stream)
  const gemini = geminiUsage(status)
  const voice = voiceUsage(status)
  return (
    <header className="border-b bg-card">
      <div className="flex flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
        <h1 className="text-2xl font-bold tracking-tight">SeeSay</h1>
        <nav aria-label="Pages">
          <ul className="flex gap-1">
            {PAGES.map(([id, label, href]) => (
              <li key={id}>
                <a
                  href={href}
                  aria-current={page === id ? 'page' : undefined}
                  className={cn(
                    'rounded-md px-3 py-1.5 text-sm font-medium',
                    page === id ? 'bg-primary text-primary-foreground' : 'hover:bg-accent',
                  )}
                >
                  {label}
                </a>
              </li>
            ))}
          </ul>
        </nav>
        <ul className="flex flex-wrap items-center gap-2" aria-label="System state">
          <Chip tone={live.tone}>
            <Circle className="size-3 fill-current" aria-hidden />
            {live.text}
          </Chip>
          <Chip tone={privacy.tone}>
            {privacy.tone === 'bad' ? <EyeOff className="size-4" aria-hidden /> : <Eye className="size-4" aria-hidden />}
            {privacy.text}
          </Chip>
          <Chip
            tone={gemini ? 'idle' : 'warn'}
            label={gemini ? `Gemini requests today: ${gemini}` : 'Gemini requests today: unknown'}
          >
            Gemini today {gemini ?? '?'}
          </Chip>
          <Chip
            tone="idle"
            label={voice ? `ElevenLabs voice today: ${voice}` : "Voice: the phone's own"}
          >
            {voice ? `Voice ${voice}` : 'Voice: phone'}
          </Chip>
          <Chip tone="idle" label="Strategy: server only">
            Strategy server_only
          </Chip>
          {status && (
            <Chip tone="idle" label={`Backend version ${status.version}`}>
              v{status.version}
            </Chip>
          )}
        </ul>
        <div className="ml-auto flex items-center gap-4">
          <label className="flex items-center gap-2 text-sm">
            {dark ? <Moon className="size-4" aria-hidden /> : <Sun className="size-4" aria-hidden />}
            Dark theme
            <Switch checked={dark} onCheckedChange={onDark} aria-label="Dark theme" />
          </label>
          <label className="flex items-center gap-2 text-sm">
            <Type className="size-4" aria-hidden />
            Large text
            <Switch checked={large} onCheckedChange={onLarge} aria-label="Large text" />
          </label>
        </div>
      </div>
    </header>
  )
}
