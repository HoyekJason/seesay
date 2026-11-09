// Day 1 screen: proves the iPhone reaches the server over trusted HTTPS.
// Camera, streaming, filtering, detection and voice are added module by module.
import { useEffect, useState } from 'react'
import { fetchSystemConfig, type SystemConfig } from './api/system.ts'

type ServerState =
  | { kind: 'loading' }
  | { kind: 'ok'; config: SystemConfig }
  | { kind: 'error'; message: string }

export default function App() {
  const [server, setServer] = useState<ServerState>({ kind: 'loading' })
  const secure = window.isSecureContext
  const hasCamera = Boolean(navigator.mediaDevices?.getUserMedia)

  useEffect(() => {
    fetchSystemConfig()
      .then((config) => setServer({ kind: 'ok', config }))
      .catch((err: unknown) =>
        setServer({ kind: 'error', message: err instanceof Error ? err.message : String(err) }),
      )
  }, [])

  return (
    <main>
      <h1>Describe the World</h1>
      <ul aria-live="polite">
        <li className={secure ? 'ok' : 'bad'}>
          {secure ? 'Secure connection.' : 'Not secure: install and trust the certificate.'}
        </li>
        <li className={hasCamera ? 'ok' : 'bad'}>
          {hasCamera ? 'Camera available.' : 'Camera not available on this connection.'}
        </li>
        <li className={server.kind === 'ok' ? 'ok' : server.kind === 'error' ? 'bad' : ''}>
          {server.kind === 'loading' && 'Contacting the server…'}
          {server.kind === 'ok' && `Server connected. Mode: ${server.config.strategy}.`}
          {server.kind === 'error' && `Server not reachable: ${server.message}`}
        </li>
      </ul>
    </main>
  )
}
