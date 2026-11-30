// Non-visual feedback: a short sound, a haptic tap and a spoken announcement for every state
// change, so the app can be used without looking at the screen.
//
// Sound is the cue to rely on: iOS does not fire haptics while the camera is active (Expo
// haptics documentation), and the camera is active whenever this app is streaming. Haptics are
// still requested — they work on the settings and test screens, and on Android.
import { createAudioPlayer, setAudioModeAsync, type AudioPlayer } from 'expo-audio'
import * as Haptics from 'expo-haptics'
import { AccessibilityInfo } from 'react-native'

/** listen: recording a question started; sent: question sent; thinking: soft tick while waiting. */
export type Cue = 'start' | 'stop' | 'error' | 'listen' | 'sent' | 'thinking' | 'obstacle'

const SOURCES: Record<Cue, number> = {
  start: require('../../assets/sounds/start.wav'),
  stop: require('../../assets/sounds/stop.wav'),
  error: require('../../assets/sounds/error.wav'),
  listen: require('../../assets/sounds/listen.wav'),
  sent: require('../../assets/sounds/sent.wav'),
  thinking: require('../../assets/sounds/thinking.wav'),
  obstacle: require('../../assets/sounds/obstacle.wav'), // three bright beeps (0.11.0)
}

const players: Partial<Record<Cue, AudioPlayer>> = {}

/** Sounds should be heard even with the ring/silent switch on silent: these are the app's cues. */
export async function prepareCues(): Promise<void> {
  try {
    await setAudioModeAsync({ playsInSilentMode: true })
  } catch {
    // Audio mode not available: the cues may be silent in silent mode.
  }
}

/** The player of one cue sound (created once). */
export function cuePlayer(cue: Cue): AudioPlayer {
  return (players[cue] ??= createAudioPlayer(SOURCES[cue]))
}

export function playSound(cue: Cue): void {
  try {
    const player = cuePlayer(cue)
    void player.seekTo(0).then(() => player.play())
  } catch {
    // A missing sound must never break the app.
  }
}

/** Pause every cue sound — before an answer is spoken, so no cue starts on top of the speech. */
export function silenceCues(): void {
  for (const player of Object.values(players)) {
    try {
      player?.pause()
    } catch {
      // nothing to stop
    }
  }
}

export function haptic(cue: Cue): void {
  const type =
    cue === 'error'
      ? Haptics.NotificationFeedbackType.Error
      : cue === 'start' || cue === 'listen'
        ? Haptics.NotificationFeedbackType.Success
        : Haptics.NotificationFeedbackType.Warning
  void Haptics.notificationAsync(type).catch(() => undefined)
}

/** Sound + haptic together. */
export function cue(kind: Cue): void {
  playSound(kind)
  haptic(kind)
}

/** Spoken by VoiceOver / TalkBack when a screen reader is running. */
export function announce(message: string): void {
  AccessibilityInfo.announceForAccessibility(message)
}

export function releaseCues(): void {
  for (const key of Object.keys(players) as Cue[]) {
    players[key]?.remove()
    delete players[key]
  }
}
