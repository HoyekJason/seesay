// Getting the microphone ready (0.13.3 fix): release first, then prepare; one retry.
import { prepareRecording, RETRY_PAUSE_MS, type RecordingSteps } from './recording'

function steps(failures: number, recording = false) {
  const log: string[] = []
  let left = failures
  const s: RecordingSteps = {
    stopPlayback: () => {
      log.push('stop-playback')
    },
    stopSpeech: async () => {
      log.push('stop-speech')
    },
    isRecording: () => recording,
    stopRecorder: async () => {
      log.push('stop-recorder')
    },
    setRecordingMode: async (on) => {
      log.push(on ? 'mode:record' : 'mode:play')
    },
    prepare: async () => {
      log.push('prepare')
      if (left-- > 0) throw new Error('Failed to prepare recorder')
    },
    wait: async (ms) => {
      log.push(`wait:${ms}`)
    },
  }
  return { s, log }
}

describe('prepareRecording', () => {
  it('releases the player and the speech, then allows recording, then prepares', async () => {
    const { s, log } = steps(0)
    await expect(prepareRecording(s)).resolves.toBe(false)
    expect(log).toEqual(['stop-playback', 'stop-speech', 'mode:record', 'prepare'])
  })

  it('stops a recorder left recording first', async () => {
    const { s, log } = steps(0, true)
    await prepareRecording(s)
    expect(log.indexOf('stop-recorder')).toBeLessThan(log.indexOf('mode:record'))
  })

  it('resets the audio mode and retries once when preparing fails', async () => {
    const { s, log } = steps(1)
    await expect(prepareRecording(s)).resolves.toBe(true)
    expect(log.slice(3)).toEqual(['prepare', 'mode:play', `wait:${RETRY_PAUSE_MS}`, 'mode:record', 'prepare'])
  })

  it('reports a second failure', async () => {
    const { s } = steps(2)
    await expect(prepareRecording(s)).rejects.toThrow('Failed to prepare recorder')
  })
})
