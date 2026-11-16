// The server address is a setting, not a constant: the same app must reach the backend on a
// LAN IP, a phone-hotspot IP or a tunnel URL. Pure functions (unit-tested).

export interface ServerUrls {
  /** e.g. https://192.168.40.101:8000 — no trailing slash */
  http: string
  /** e.g. wss://192.168.40.101:8000 */
  ws: string
}

const DEFAULT_PORT = '8000'

/**
 * Turn what the user typed into the two base URLs.
 *   "192.168.40.101"            -> http://192.168.40.101:8000   (bare host: plain HTTP, port 8000)
 *   "192.168.40.101:8000"       -> http://192.168.40.101:8000
 *   "https://192.168.40.101:8000" stays as typed
 *   "https://abc.trycloudflare.com/" -> https://abc.trycloudflare.com
 * Returns null when it is not a usable address.
 */
export function parseServerAddress(input: string): ServerUrls | null {
  let text = input.trim().replace(/\/+$/, '')
  if (!text || /\s/.test(text)) return null
  const hasScheme = /^[a-z][a-z0-9+.-]*:\/\//i.test(text)
  if (!hasScheme) text = `http://${text}`
  const match = /^(https?|wss?):\/\/([^/?#]+)$/i.exec(text)
  if (!match) return null
  const scheme = match[1]!.toLowerCase()
  let host = match[2]!
  if (host.includes('@')) return null // no credentials in the address
  const secure = scheme === 'https' || scheme === 'wss'
  // A bare IP or name typed without scheme and port means the backend's default port.
  if (!hasScheme && !/:\d+$/.test(host)) host = `${host}:${DEFAULT_PORT}`
  if (!/^[a-z0-9.-]+(:\d{1,5})?$/i.test(host) && !/^\[[0-9a-f:]+\](:\d{1,5})?$/i.test(host)) return null
  return { http: `${secure ? 'https' : 'http'}://${host}`, ws: `${secure ? 'wss' : 'ws'}://${host}` }
}

/** Headers for every request: the shared access token when one is set (never in the URL). */
export function authHeaders(token: string): Record<string, string> {
  const trimmed = token.trim()
  return trimmed ? { Authorization: `Bearer ${trimmed}` } : {}
}
