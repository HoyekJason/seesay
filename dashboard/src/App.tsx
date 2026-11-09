// Live view on top; system status and stream events below.
// Timeline, search and history are added module by module.
import { LiveView } from './live/LiveView.tsx'
import { EventLog } from './status/EventLog.tsx'
import { StatusPanel } from './status/StatusPanel.tsx'

export default function App() {
  return (
    <main>
      <h1>Describe the World — Dashboard</h1>
      <LiveView />
      <div className="columns">
        <StatusPanel />
        <EventLog />
      </div>
    </main>
  )
}
