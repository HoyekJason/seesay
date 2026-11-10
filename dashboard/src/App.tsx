// Live view on top, then the frame timeline; system status and stream events below.
// Search and history are added module by module.
import { LiveView } from './live/LiveView.tsx'
import { EventLog } from './status/EventLog.tsx'
import { useEventStream } from './status/events.ts'
import { StatusPanel } from './status/StatusPanel.tsx'
import { Timeline } from './timeline/index.ts'

export default function App() {
  const events = useEventStream() // one WebSocket shared by the timeline and the event log
  return (
    <main>
      <h1>Describe the World — Dashboard</h1>
      <LiveView />
      <Timeline events={events} />
      <div className="columns">
        <StatusPanel />
        <EventLog events={events} />
      </div>
    </main>
  )
}
