// Day 1: status only. Live view, timeline, search and history are added module by module.
import { StatusPanel } from './status/StatusPanel.tsx'

export default function App() {
  return (
    <main>
      <h1>Describe the World — Dashboard</h1>
      <StatusPanel />
    </main>
  )
}
