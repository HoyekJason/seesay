// Keeper exception (0.10.0): a SERVER setting — the one enrolled keeper's face may stay
// unblurred. Enrolment and deletion are on the dashboard; the phone only reads the state and
// switches the exception on or off (GET /api/keeper, PUT /api/keeper/exception).
// Not the same as the Emergency contact (keeperName / keeperPhone), which stays on the phone.
import { authHeaders, type ServerUrls } from './server'

export interface FaceKeeperState {
  enrolled: boolean
  name: string | null
  exception_enabled: boolean
  available: boolean
}

/** What the Settings screen says about the keeper exception (also read by VoiceOver). */
export function faceKeeperSummary(state: FaceKeeperState | null): string {
  if (!state) return 'Not loaded: check the server address.'
  if (!state.available) return 'The server cannot recognise faces now: everyone is blurred.'
  if (!state.enrolled) return 'No keeper enrolled. Enrol one on the dashboard. Everyone is blurred.'
  return state.exception_enabled
    ? `On: ${state.name ?? 'the keeper'}'s face stays unblurred and answers may use their name.`
    : `Off: everyone is blurred, ${state.name ?? 'the keeper'} too.`
}

export async function fetchFaceKeeper(urls: ServerUrls, token: string): Promise<FaceKeeperState> {
  const res = await fetch(`${urls.http}/api/keeper`, { headers: { Accept: 'application/json', ...authHeaders(token) } })
  if (!res.ok) throw new Error(`The server answered ${res.status}.`)
  return (await res.json()) as FaceKeeperState
}

export async function setFaceKeeperException(
  urls: ServerUrls,
  token: string,
  enabled: boolean,
): Promise<FaceKeeperState> {
  const res = await fetch(`${urls.http}/api/keeper/exception`, {
    method: 'PUT',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json', ...authHeaders(token) },
    body: JSON.stringify({ enabled }),
  })
  if (res.status === 409) throw new Error('No keeper is enrolled. Enrol one on the dashboard.')
  if (!res.ok) throw new Error(`The server answered ${res.status}.`)
  return (await res.json()) as FaceKeeperState
}
