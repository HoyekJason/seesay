// The device id returned by POST /api/sessions, remembered so sessions group per phone.
// Storage can be unavailable (private mode): then each Start registers a new device.

const KEY = 'mmai.deviceId'

export function loadDeviceId(): string | null {
  try {
    return localStorage.getItem(KEY)
  } catch {
    return null
  }
}

export function saveDeviceId(id: string): void {
  try {
    localStorage.setItem(KEY, id)
  } catch {
    // ignore
  }
}
