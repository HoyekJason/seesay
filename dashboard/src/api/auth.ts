// Access token (only when the backend has API_TOKEN set). The dashboard hands the token to
// POST /api/auth/login once; the backend then keeps it in an HttpOnly cookie, which the browser
// sends with every request, image and WebSocket. The token is never stored by this page and
// never put in a URL.

export interface AuthState {
  required: boolean
  authorized: boolean
}

export async function checkAuth(fetchImpl: typeof fetch = fetch): Promise<AuthState> {
  const res = await fetchImpl('/api/auth/check', { headers: { Accept: 'application/json' } })
  if (!res.ok) throw new Error(`Server answered ${res.status}`)
  const body = (await res.json()) as Partial<AuthState>
  return { required: body.required === true, authorized: body.authorized === true }
}

/** Returns true when the token was accepted. */
export async function login(token: string, fetchImpl: typeof fetch = fetch): Promise<boolean> {
  const res = await fetchImpl('/api/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token }),
  })
  if (res.status === 401) return false
  if (!res.ok) throw new Error(`Server answered ${res.status}`)
  return true
}
