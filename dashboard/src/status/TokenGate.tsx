// Shown instead of the dashboard when the backend requires an access token and this browser
// has not presented it yet.
import { useState, type FormEvent } from 'react'
import { login } from '../api/auth.ts'

export function TokenGate({ onAuthorized }: { onAuthorized: () => void }) {
  const [token, setToken] = useState('')
  const [message, setMessage] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setBusy(true)
    setMessage(null)
    try {
      if (await login(token)) onAuthorized()
      else setMessage('That token was not accepted.')
    } catch (err) {
      setMessage(`Could not reach the server: ${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="panel token-gate">
      <h2>Access token required</h2>
      <p>This server is protected. Enter the access token from its .env file (API_TOKEN).</p>
      <form onSubmit={(event) => void submit(event)}>
        <label htmlFor="access-token">Access token</label>
        <input
          id="access-token"
          type="password"
          autoComplete="off"
          value={token}
          onChange={(event) => setToken(event.target.value)}
          required
        />
        <button type="submit" disabled={busy || token.length === 0}>
          {busy ? 'Checking…' : 'Open dashboard'}
        </button>
      </form>
      {message && (
        <p role="alert" className="token-error">
          {message}
        </p>
      )}
    </section>
  )
}
