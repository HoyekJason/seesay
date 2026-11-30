// Keeper exception (0.10.0): enrol the one keeper, switch the exception on/off, delete.
// GET/POST/DELETE /api/keeper and PUT /api/keeper/exception. Pure helpers in keeper.test.ts.

export interface KeeperState {
  enrolled: boolean
  name: string | null
  photos: number
  enrolled_at: string | null
  exception_enabled: boolean
  available: boolean // SFace loaded on the server
}

const MESSAGES: Record<string, string> = {
  consent_required: 'Tick the consent box first.',
  name_required: 'Type the keeper’s name (1 to 60 characters).',
  photo_count: 'Choose 3 to 5 photos.',
  photo_too_large: 'A photo is too large (8 MB at most).',
  bad_image: 'A file is not an image.',
  no_single_face: 'Each photo needs exactly one clear, large face.',
  not_same_person: 'The photos do not look like one person.',
  keeper_exists: 'A keeper is already enrolled: delete it first.',
  no_keeper: 'No keeper is enrolled.',
  recognizer_unavailable: 'The face models are not loaded on the server.',
}

/** A readable message for the server's error body ({detail: {code, message, photo?}}). */
export function keeperError(status: number, body: unknown): string {
  const detail = (body as { detail?: unknown } | null)?.detail
  if (detail && typeof detail === 'object') {
    const { code, message, photo } = detail as { code?: string; message?: string; photo?: number }
    const text = (code && MESSAGES[code]) ?? message ?? `Server answered ${status}`
    return photo ? `${text} (photo ${photo})` : text
  }
  if (typeof detail === 'string') return detail
  return `Server answered ${status}`
}

async function send(path: string, init: RequestInit, fetchImpl: typeof fetch): Promise<Response> {
  const res = await fetchImpl(path, { ...init, headers: { Accept: 'application/json', ...(init.headers ?? {}) } })
  if (!res.ok) {
    let body: unknown = null
    try {
      body = await res.json()
    } catch {
      // not JSON
    }
    throw new Error(keeperError(res.status, body))
  }
  return res
}

export async function fetchKeeper(fetchImpl: typeof fetch = fetch): Promise<KeeperState> {
  return (await (await send('/api/keeper', {}, fetchImpl)).json()) as KeeperState
}

export async function enrolKeeper(
  name: string,
  consent: boolean,
  photos: File[],
  fetchImpl: typeof fetch = fetch,
): Promise<KeeperState> {
  const form = new FormData()
  form.append('name', name)
  form.append('consent', consent ? 'true' : 'false')
  for (const photo of photos) form.append('photos', photo, photo.name)
  return (await (await send('/api/keeper', { method: 'POST', body: form }, fetchImpl)).json()) as KeeperState
}

export async function setKeeperException(enabled: boolean, fetchImpl: typeof fetch = fetch): Promise<KeeperState> {
  const init: RequestInit = {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled }),
  }
  return (await (await send('/api/keeper/exception', init, fetchImpl)).json()) as KeeperState
}

export async function deleteKeeper(fetchImpl: typeof fetch = fetch): Promise<{ frames_deleted: number }> {
  return (await (await send('/api/keeper', { method: 'DELETE' }, fetchImpl)).json()) as { frames_deleted: number }
}
