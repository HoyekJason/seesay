// Getting the microphone ready (0.13.3 fix, iPhone test Dec 1: once "prepareToRecordAsync has
// failed - Failed to prepare recorder", fixed only by restarting Expo Go).
//
// Before preparing, everything that may still hold the audio session is released, in order:
// the answer's player, the phone's speech (waited for), a recorder left recording; then the
// audio mode allows recording. If preparing still fails, the audio mode is reset (recording
// off, a short pause, recording on) and preparing is tried ONCE more; a second failure is
// reported as before. No Expo imports: the steps are passed in (recording.test.ts).

export const RETRY_PAUSE_MS = 250

export interface RecordingSteps {
  stopPlayback: () => void
  stopSpeech: () => Promise<void>
  isRecording: () => boolean
  stopRecorder: () => Promise<void>
  setRecordingMode: (on: boolean) => Promise<void>
  prepare: () => Promise<void>
  wait: (ms: number) => Promise<void>
}

/** Resolves `true` when it worked only after the retry; throws the second failure. */
export async function prepareRecording(steps: RecordingSteps): Promise<boolean> {
  steps.stopPlayback()
  await steps.stopSpeech().catch(() => undefined)
  if (steps.isRecording()) await steps.stopRecorder().catch(() => undefined)
  await steps.setRecordingMode(true)
  try {
    await steps.prepare()
    return false
  } catch {
    await steps.setRecordingMode(false).catch(() => undefined)
    await steps.wait(RETRY_PAUSE_MS)
    await steps.setRecordingMode(true)
    await steps.prepare()
    return true
  }
}
