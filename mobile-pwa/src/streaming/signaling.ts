// HTTP signaling with the backend (same origin, proxied by Vite). Non-trickle ICE: the offer is
// sent once gathering is complete, and the answer already holds the server's candidates.

export class HttpError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'HttpError'
    this.status = status
  }
}

async function postJson<T>(url: string, body: unknown): Promise<T> {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok) {
    const detail = await res.json().then((b: { detail?: unknown }) => b.detail).catch(() => null)
    throw new HttpError(res.status, typeof detail === 'string' ? detail : `Server answered ${res.status}`)
  }
  return (await res.json()) as T
}

export interface SessionInfo {
  id: string
  device_id: string
  strategy: string
}

export function createSession(deviceId: string | null): Promise<SessionInfo> {
  return postJson<SessionInfo>('/api/sessions', deviceId ? { device_id: deviceId } : {})
}

export function postOffer(sessionId: string, offer: RTCSessionDescription): Promise<RTCSessionDescriptionInit> {
  return postJson('/api/stream/offer', { session_id: sessionId, sdp: offer.sdp, type: offer.type })
}

/** Resolve when ICE gathering is complete, or after `timeoutMs` with what we have. */
export function waitForIceGathering(pc: RTCPeerConnection, timeoutMs = 3000): Promise<void> {
  if (pc.iceGatheringState === 'complete') return Promise.resolve()
  return new Promise((resolve) => {
    const done = () => {
      clearTimeout(timer)
      pc.removeEventListener('icegatheringstatechange', check)
      resolve()
    }
    const check = () => {
      if (pc.iceGatheringState === 'complete') done()
    }
    const timer = setTimeout(done, timeoutMs)
    pc.addEventListener('icegatheringstatechange', check)
  })
}
