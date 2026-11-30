// Saying an obstacle warning (0.13.2 fix, iPhone test Dec 1): the beep played but the phrase was
// often lost, and a warning could start just before or during an answer and cut it off.
//
// Now one warning at a time, in order:
//   1. never while a question is being asked or answered (no beep either);
//   2. the audio mode is set to playback (after a failed recording it could stay in recording
//      mode, where iOS routes speech to the quiet earpiece);
//   3. the beep plays and is ALLOWED TO END before anything is said (beep and speech used to
//      start at the same moment and the speech was dropped);
//   4. still not busy? then the phrase: queued for VoiceOver when it runs (a plain announcement
//      is dropped when VoiceOver is already talking), else the phone's voice, waiting for it to
//      finish.
// A question that starts calls `stop()`: the warning's speech is cut and nothing else plays.

export const BEEP_MS = 450 // the obstacle sound is 340 ms; a little margin before speaking

export interface WarningDeps {
  isBusy: () => boolean
  setPlaybackMode: () => Promise<void>
  playBeep: () => void
  screenReader: () => Promise<boolean>
  /** VoiceOver, queued after whatever it is saying. */
  announceQueued: (text: string) => void
  /** The phone's own voice; `done` once it finished, was stopped or failed. */
  speak: (text: string, done: () => void) => void
  stopSpeech: () => void
  wait: (ms: number) => Promise<void>
}

export type WarningOutcome = 'spoken' | 'announced' | 'busy' | 'already-warning' | 'stopped'

export class WarningSpeaker {
  private active = false
  private generation = 0

  constructor(private readonly deps: WarningDeps) {}

  /** A warning is being said (beep or phrase). */
  get speaking(): boolean {
    return this.active
  }

  async say(text: string): Promise<WarningOutcome> {
    const { deps } = this
    if (deps.isBusy()) return 'busy'
    if (this.active) return 'already-warning' // about "now": a second one is not queued
    this.active = true
    const mine = ++this.generation
    const stopped = () => mine !== this.generation
    try {
      await deps.setPlaybackMode()
      if (stopped()) return 'stopped'
      if (deps.isBusy()) return 'busy'
      deps.playBeep()
      await deps.wait(BEEP_MS)
      if (stopped()) return 'stopped'
      if (deps.isBusy()) return 'busy' // a question started during the beep: say nothing
      if (await deps.screenReader()) {
        deps.announceQueued(text)
        return 'announced'
      }
      await new Promise<void>((resolve) => deps.speak(text, resolve))
      return stopped() ? 'stopped' : 'spoken'
    } finally {
      if (!stopped()) this.active = false
    }
  }

  /** A question starts: cut the warning now. */
  stop(): void {
    this.generation += 1
    if (this.active) this.deps.stopSpeech()
    this.active = false
  }
}
