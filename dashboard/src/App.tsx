// Live view on top, then the frame timeline; system status and stream events below.
// The question history (with an ask box) sits under the timeline.
import { useEffect, useState } from 'react'
import { checkAuth } from './api/auth.ts'
import { QuestionHistory } from './history/index.ts'
import { LiveView } from './live/LiveView.tsx'
import { EventLog } from './status/EventLog.tsx'
import { privacyMessage, useEventStream } from './status/events.ts'
import { StatusPanel } from './status/StatusPanel.tsx'
import { TokenGate } from './status/TokenGate.tsx'
import { Timeline } from './timeline/index.ts'

type Access = 'checking' | 'open' | 'token-needed' | 'unreachable'

export default function App() {
  const [access, setAccess] = useState<Access>('checking')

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
      <main>
        <h1>Describe the World — Dashboard</h1>
        <TokenGate onAuthorized={() => setAccess('open')} />
      </main>
    )
  }
  return <Dashboard />
}

function Dashboard() {
  const events = useEventStream() // one WebSocket shared by the timeline and the event log
  return (
    <main>
      <h1>Describe the World — Dashboard</h1>
      <LiveView
        stalled={events.stream?.live === true && events.stream.stalled === true}
        privacyNotice={privacyMessage(events.stream)}
      />
      <Timeline events={events} />
      <QuestionHistory events={events} />
      <div className="columns">
        <StatusPanel />
        <EventLog events={events} />
      </div>
    </main>
  )
}
