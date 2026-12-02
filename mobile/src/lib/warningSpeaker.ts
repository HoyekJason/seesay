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
//
// One waiting warning (0.13.4, iPhone test Dec 2: a door warning 0.17 s after a chair warning
// was lost): a warning that arrives while another is being said waits in ONE slot and is said
// right after it, if it is still under WAITING_MAX_AGE_MS old. A second one while the slot is
// taken is dropped ('dropped-extra'); a waiting one that got too old is dropped ('dropped-old').
// Busy rules are unchanged: a question or an answer drops it, and `stop()` empties the slot.
// Every outcome is reported through `onOutcome` (the phone's log, sent with the timings).

export const BEEP_MS = 450 // the obstacle sound is 340 ms; a little margin before speaking
export const WAITING_MAX_AGE_MS = 2000 // a waiting warning older than this is about the past

// Safety timers (0.13.4, iPhone log Dec 2: after one warning every later one was "dropped-extra"
// — a step never reported that it ended, so the warning stayed "active" for good). Each step now
// also has a timer; whichever comes first, the step's own callback or the timer, moves on and
// finally clears the slot. A timed-out phrase is not stopped (it may still be playing).
export const STEP_EXTRA_MS = 1000
export const STEP_MAX_MS = 4000
export const MS_PER_CHAR = 80 // about 12 characters a second at rate 1, a little slower than the voice
// iPhone check of 97e523a (Dec 2): "Person ahead." cut off, "Door ahead." only beeped. The phrase
// timer (2.04 s for "Person ahead.") ignored the speech rate setting (0.5-2), so the slot was freed
// while iOS was still speaking and the next warning changed the audio mode, beeped and queued its
// phrase on top of it. Now the timer is the estimate at the set rate + 1.5 s, and the slot is
// freed only once the voice is really silent (`isSpeaking`, polled, at most SPEECH_DRAIN_MAX_MS
// more) — the next warning never starts during a phrase.
export const PHRASE_EXTRA_MS = 1500
export const PHRASE_MAX_MS = 8000
export const SPEECH_POLL_MS = 100
export const SPEECH_DRAIN_MAX_MS = 3000

/** How long the phrase may take: an estimate from its length at this rate + 1.5 s, at most 8 s. */
export function phraseTimeoutMs(text: string, rate = 1): number {
  const r = rate > 0 ? rate : 1
  return Math.min(PHRASE_MAX_MS, Math.round((text.length * MS_PER_CHAR) / r) + PHRASE_EXTRA_MS)
}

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
  /** The phone's voice is still speaking (expo-speech isSpeakingAsync). */
  isSpeaking?: () => Promise<boolean>
  /** The speech rate setting (1 = normal), for the phrase timer. */
  rate?: () => number
  /** Milliseconds clock (Date.now). */
  now?: () => number
  /** Every warning's final outcome, for the phone's log. */
  onOutcome?: (text: string, outcome: WarningOutcome) => void
}

export type WarningOutcome =
  | 'spoken'
  | 'announced'
  | 'busy'
  | 'stopped'
  | 'waiting' // in the slot; its final outcome is reported later
  | 'dropped-extra'
  | 'dropped-old'
  | 'timed-out' // the phrase never reported its end: the safety timer cleared the slot

export class WarningSpeaker {
  private active = false
  private generation = 0
  private waiting: { text: string; at: number } | null = null
  /** Ends the step in progress at once (its timer cleared): used by `stop()`. */
  private endStep: (() => void) | null = null

  constructor(private readonly deps: WarningDeps) {}

  private now(): number {
    return this.deps.now ? this.deps.now() : Date.now()
  }

  private report(text: string, outcome: WarningOutcome): WarningOutcome {
    if (outcome !== 'waiting') this.deps.onOutcome?.(text, outcome)
    return outcome
  }

  /** A warning is waiting for the current one to end. */
  get hasWaiting(): boolean {
    return this.waiting !== null
  }

  /** A warning is being said (beep or phrase). */
  get speaking(): boolean {
    return this.active
  }

  async say(text: string): Promise<WarningOutcome> {
    if (this.deps.isBusy()) return this.report(text, 'busy')
    if (this.active) {
      if (this.waiting) return this.report(text, 'dropped-extra') // one slot only
      this.waiting = { text, at: this.now() }
      return 'waiting'
    }
    const outcome = this.report(text, await this.sayNow(text))
    void this.next()
    return outcome
  }

  /** The waiting warning, right after the current one: said if still recent, else dropped. */
  private async next(): Promise<void> {
    const item = this.waiting
    if (!item || this.active) return
    this.waiting = null
    if (this.now() - item.at > WAITING_MAX_AGE_MS) {
      this.report(item.text, 'dropped-old')
      return
    }
    await this.say(item.text)
  }

  /** Runs one step; resolves true when it ended by itself, false when the timer ended it. */
  private guarded(ms: number, step: (done: () => void) => void): Promise<boolean> {
    return new Promise<boolean>((resolve) => {
      let settled = false
      const finish = (ended: boolean) => {
        if (settled) return
        settled = true
        clearTimeout(timer)
        if (this.endStep === cancel) this.endStep = null
        resolve(ended)
      }
      const timer = setTimeout(() => finish(false), ms)
      const done = () => finish(true)
      const cancel = () => finish(false)
      this.endStep = cancel
      try {
        step(done)
      } catch {
        done()
      }
    })
  }

  /** Waits while the phone's voice is speaking, at most SPEECH_DRAIN_MAX_MS; true = silent. */
  private async untilSilent(stopped: () => boolean): Promise<boolean> {
    const { isSpeaking } = this.deps
    if (!isSpeaking) return true
    for (let i = 0; i < SPEECH_DRAIN_MAX_MS / SPEECH_POLL_MS && !stopped(); i++) {
      let speaking = false
      await this.guarded(SPEECH_POLL_MS * 5, (done) => {
        isSpeaking().then((on) => {
          speaking = on
          done()
        }, done)
      })
      if (!speaking) return true
      await new Promise<void>((resolve) => setTimeout(resolve, SPEECH_POLL_MS))
    }
    return false
  }

  private async sayNow(text: string): Promise<WarningOutcome> {
    const { deps } = this
    this.active = true
    const mine = ++this.generation
    const stopped = () => mine !== this.generation
    try {
      // Nothing is changed while the voice is still speaking (a phrase that timed out, or any
      // other speech): no audio mode change, no beep on top of it.
      const silent = await this.untilSilent(stopped)
      if (stopped()) return 'stopped'
      if (deps.isBusy()) return 'busy'
      // iPhone log (Dec 2, 10:04 UTC): after the first phrase iOS left one stuck "speaking"
      // (cut off, no done callback) and every later phrase queued silently behind it. Not
      // busy, so only a warning phrase can be speaking: clear it before this one.
      if (!silent) deps.stopSpeech()
      await this.guarded(STEP_MAX_MS, (done) => {
        deps.setPlaybackMode().then(done, done)
      })
      if (stopped()) return 'stopped'
      if (deps.isBusy()) return 'busy'
      deps.playBeep()
      await this.guarded(BEEP_MS + STEP_EXTRA_MS, (done) => {
        deps.wait(BEEP_MS).then(done, done)
      })
      if (stopped()) return 'stopped'
      if (deps.isBusy()) return 'busy' // a question started during the beep: say nothing
      let reader = false
      await this.guarded(STEP_EXTRA_MS, (done) => {
        deps.screenReader().then((on) => {
          reader = on
          done()
        }, done)
      })
      if (stopped()) return 'stopped'
      if (reader) {
        deps.announceQueued(text)
        return 'announced'
      }
      const rate = deps.rate ? deps.rate() : 1
      const ended = await this.guarded(phraseTimeoutMs(text, rate), (done) => deps.speak(text, done))
      if (stopped()) return 'stopped'
      await this.untilSilent(stopped) // the slot is freed only when the voice is silent
      if (stopped()) return 'stopped'
      return ended ? 'spoken' : 'timed-out'
    } finally {
      if (!stopped()) this.active = false
    }
  }

  /** A question starts: cut the warning now. */
  stop(): void {
    if (this.waiting) this.report(this.waiting.text, 'busy')
    this.waiting = null
    this.generation += 1
    this.endStep?.() // the step's timer is cleared and the warning ends as 'stopped'
    if (this.active) this.deps.stopSpeech()
    this.active = false
  }
}
