// Rear camera access with clear, speakable error messages.

export type CameraErrorKind = 'insecure' | 'unsupported' | 'denied' | 'no-camera' | 'busy' | 'unknown'

export class CameraError extends Error {
  readonly kind: CameraErrorKind

  constructor(kind: CameraErrorKind, detail?: string) {
    super(cameraErrorMessage(kind, detail))
    this.name = 'CameraError'
    this.kind = kind
  }
}

export function cameraErrorMessage(kind: CameraErrorKind, detail?: string): string {
  switch (kind) {
    case 'insecure':
      return 'This page is not secure, so the camera is blocked. Open it with https and trust the certificate.'
    case 'unsupported':
      return 'This browser cannot use the camera on this page.'
    case 'denied':
      return 'Camera access was denied. Allow the camera for this site (Safari: aA, Website Settings, Camera), then press Start again.'
    case 'no-camera':
      return 'No camera was found on this device.'
    case 'busy':
      return 'The camera is being used by another app. Close that app, then press Start again.'
    case 'unknown':
      return `The camera could not start${detail ? `: ${detail}` : '.'}`
  }
}

/** Problems we can detect before asking for the camera. */
export function cameraPreflight(
  secure: boolean = window.isSecureContext,
  mediaDevices: MediaDevices | undefined = navigator.mediaDevices,
): CameraErrorKind | null {
  if (!secure) return 'insecure'
  if (!mediaDevices?.getUserMedia) return 'unsupported'
  return null
}

/** Map a getUserMedia failure (DOMException name) to a kind. */
export function classifyCameraError(err: unknown): CameraErrorKind {
  const name = err instanceof Error || err instanceof DOMException ? err.name : ''
  switch (name) {
    case 'NotAllowedError':
    case 'SecurityError':
    case 'PermissionDeniedError':
      return 'denied'
    case 'NotFoundError':
    case 'DevicesNotFoundError':
    case 'OverconstrainedError':
      return 'no-camera'
    case 'NotReadableError':
    case 'TrackStartError':
    case 'AbortError':
      return 'busy'
    default:
      return 'unknown'
  }
}

/** Rear camera, preferring 1280x720 at 30 fps. Throws CameraError. */
export async function openRearCamera(): Promise<MediaStream> {
  const pre = cameraPreflight()
  if (pre) throw new CameraError(pre)
  try {
    return await navigator.mediaDevices.getUserMedia({
      audio: false,
      video: {
        facingMode: { ideal: 'environment' },
        width: { ideal: 1280 },
        height: { ideal: 720 },
        frameRate: { ideal: 30 },
      },
    })
  } catch (err) {
    const kind = classifyCameraError(err)
    throw new CameraError(kind, err instanceof Error ? err.message : String(err))
  }
}
