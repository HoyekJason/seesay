// SeeSay dashboard (0.9.0), a "control room": the header with the state of everything, then the
// live view (portrait), the question history and the privacy and system panels side by side,
// the filmstrip of stored frames below, and the stream events. A second page shows the latest
// evaluation results. Dark theme by default; light and large text are switches (saved in the
// browser). The token gate appears first when the backend requires an access token.
import { lazy, Suspense, useEffect, useState } from 'react'
import { checkAuth } from './api/auth.ts'
import { QuestionHistory } from './history/index.ts'
import { LiveView } from './live/LiveView.tsx'
import { KeeperPanel } from './phone/KeeperPanel.tsx'
import { ObstaclePanel } from './phone/ObstaclePanel.tsx'
import { PhoneSettingsPanel } from './phone/PhoneSettingsPanel.tsx'
import { SosBanner } from './phone/SosBanner.tsx'
import { Header, type Page } from './shell/Header.tsx'
import { pageFromHash } from './shell/state.ts'
import { EventLog } from './status/EventLog.tsx'
import { privacyMessage, useEventStream } from './status/events.ts'
import { PrivacyPanel } from './status/PrivacyPanel.tsx'
import { StatusPanel } from './status/StatusPanel.tsx'
import { TokenGate } from './status/TokenGate.tsx'
import { useSystemStatus } from './status/useSystemStatus.ts'
import { Filmstrip } from './timeline/Filmstrip.tsx'
import { useFrames } from './timeline/useFrames.ts'

const EvaluationPage = lazy(() => import('./evaluation/EvaluationPage.tsx'))

type Access = 'checking' | 'open' | 'token-needed' | 'unreachable'

/** A preference kept in localStorage ("1" / "0"). */
function usePreference(key: string, initial: boolean): [boolean, (value: boolean) => void] {
  const [value, setValue] = useState(() => {
    const saved = window.localStorage.getItem(key)
    return saved === null ? initial : saved === '1'
  })
  const update = (next: boolean) => {
    window.localStorage.setItem(key, next ? '1' : '0')
    setValue(next)
  }
  return [value, update]
}

export default function App() {
  const [access, setAccess] = useState<Access>('checking')
  const [dark, setDark] = usePreference('seesay.dark', true)
  const [large, setLarge] = usePreference('seesay.largeText', false)

  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark)
    document.documentElement.classList.toggle('text-large', large)
  }, [dark, large])

  useEffect(() => {
    let cancelled = false
    checkAuth()
      .then((auth) => {
        if (!cancelled) setAccess(auth.required && !auth.authorized ? 'token-needed' : 'open')
      })
      .catch(() => {
        // Backend down: show the dashboard anyway; its panels report "not reachable" and retry.
        if (!cancelled) setAccess('unreachable')
      })
    return () => {
      cancelled = true
    }
  }, [])

  if (access === 'checking') return <main />
  if (access === 'token-needed') {
    return (
      <main className="mx-auto max-w-md p-6">
        <h1 className="mb-4 text-2xl font-bold">SeeSay</h1>
        <TokenGate onAuthorized={() => setAccess('open')} />
      </main>
    )
  }
  return <Dashboard dark={dark} onDark={setDark} large={large} onLarge={setLarge} />
}

interface DashboardProps {
  dark: boolean
  onDark: (dark: boolean) => void
  large: boolean
  onLarge: (large: boolean) => void
}

function Dashboard({ dark, onDark, large, onLarge }: DashboardProps) {
  const events = useEventStream() // one WebSocket for the whole page
  const system = useSystemStatus() // one status poll for the whole page
  const frames = useFrames(events)
  const [page, setPage] = useState<Page>(() => pageFromHash(window.location.hash))

  useEffect(() => {
    const onHash = () => setPage(pageFromHash(window.location.hash))
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  const stream = events.stream
  return (
    <>
      <a
        href="#live"
        className="visually-hidden focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:h-auto focus:w-auto focus:rounded focus:bg-primary focus:p-2 focus:text-primary-foreground"
      >
        Skip to the live view
      </a>
      <SosBanner events={events} />
      <Header
        page={page}
        status={system.status}
        stream={stream}
        eventsConnected={events.connected}
        dark={dark}
        onDark={onDark}
        large={large}
        onLarge={onLarge}
      />
      {page === 'evaluation' ? (
        <main className="p-4">
          <Suspense fallback={<p>Loading the evaluation…</p>}>
            <EvaluationPage />
          </Suspense>
        </main>
      ) : (
        // 0.13.3: on wide screens the first row is one window high (minus the header); the three
        // columns fill it and scroll inside, so no column stops halfway.
        <main className="grid grid-cols-[minmax(0,1fr)] gap-4 p-4 xl:grid-cols-[minmax(18rem,24rem)_minmax(0,1fr)_minmax(16rem,20rem)] xl:grid-rows-[minmax(32rem,calc(100dvh-8rem))_auto_auto]">
          <LiveView
            stalled={stream?.live === true && stream.stalled === true}
            lastFrameAgeS={stream?.last_frame_age_s ?? null}
            privacyNotice={privacyMessage(stream)}
          />
          <QuestionHistory events={events} />
          <div className="flex min-h-0 flex-col gap-4 xl:overflow-y-auto xl:pr-1">
            <PrivacyPanel status={system.status} config={system.config} frames={frames.frames} stream={stream} />
            <PhoneSettingsPanel events={events} />
            <ObstaclePanel events={events} />
            <KeeperPanel events={events} />
            <StatusPanel state={system} />
          </div>
          <div className="xl:col-span-3">
            <Filmstrip state={frames} />
          </div>
          <div className="xl:col-span-3">
            <EventLog events={events} />
          </div>
        </main>
      )}
    </>
  )
}
