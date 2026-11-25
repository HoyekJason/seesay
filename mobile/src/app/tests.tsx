// Tests and numbers — everything technical lives here since 0.8.0:
//   - Live numbers: the stream's rate, sizes and timings (the stream keeps running while this
//     screen is open) and the last question's timings;
//   - Microphone level: what the microphone hears, in dB, and whether it counts as speech at
//     the Settings level — to tune the silence detection on the iPhone (nothing is sent);
//   - the speech, audio-mode and cue tests (does speech play with the silent switch on? do the
//     cues and haptics work? haptics only work with the camera stopped).
import { RecordingPresets, setAudioModeAsync, useAudioRecorder, requestRecordingPermissionsAsync } from 'expo-audio'
import { useFocusEffect } from 'expo-router'
import * as Speech from 'expo-speech'
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { ScrollView, Text } from 'react-native'
import { SafeAreaView } from 'react-native-safe-area-context'
import { BigButton } from '../components/BigButton'
import { haptic, playSound } from '../lib/cues'
import { useLiveStats } from '../lib/liveStats'
import type { PublisherStats } from '../lib/publisher'
import { DEFAULT_SETTINGS, loadSettings, type Settings } from '../lib/settings'
import { describeLevel, MIC_LEVEL_DB, METER_EVERY_MS } from '../lib/silence'
import { colors } from '../lib/theme'

const PHRASE = 'This is a speech test. If you hear this, speech is working.'
const METER_SECONDS = 15

function statsLines(stats: PublisherStats): string[] {
  return [
    `${stats.fps.toFixed(1)} pictures per second · ${Math.round(stats.meanBytes / 1024)} kB each`,
    `Picture ${stats.width} × ${stats.height} · ${stats.acked} sent`,
    `Capture ${stats.captureMs} ms · round trip ${stats.roundTripMs} ms`,
    `Skipped ${stats.skippedBuffered} · reconnects ${stats.reconnects} · errors ${stats.serverErrors}`,
    `Buffer check ${stats.bufferedAmountSupported ? 'available' : 'not available'}`,
  ]
}

export default function TestsScreen() {
  const live = useLiveStats()
  const [settings, setSettings] = useState<Settings>(DEFAULT_SETTINGS)
  const [log, setLog] = useState<string[]>([
    'Flip the ring/silent switch to silent, then try the speech buttons in order and note which ones you hear.',
  ])
  const note = (line: string) => setLog((lines) => [`${new Date().toLocaleTimeString()}  ${line}`, ...lines].slice(0, 12))

  useFocusEffect(
    useCallback(() => {
      void loadSettings().then(setSettings)
    }, []),
  )

  // Microphone meter: records (nothing is kept or sent) only to read the level.
  const recorder = useAudioRecorder({ ...RecordingPresets.LOW_QUALITY, isMeteringEnabled: true })
  const [meter, setMeter] = useState<{ level: number | undefined; peak: number } | null>(null)
  const meterTimer = useRef<ReturnType<typeof setInterval> | null>(null)
  const levelDb = MIC_LEVEL_DB[settings.micLevel]

  const stopMeter = useCallback(async () => {
    if (meterTimer.current) clearInterval(meterTimer.current)
    meterTimer.current = null
    setMeter(null)
    try {
      if (recorder.isRecording) await recorder.stop()
    } catch {
      // already stopped
    }
    await setAudioModeAsync({ allowsRecording: false, playsInSilentMode: true }).catch(() => undefined)
  }, [recorder])

  const startMeter = async () => {
    if (meterTimer.current) return void stopMeter()
    const permission = await requestRecordingPermissionsAsync()
    if (!permission.granted) return note('Microphone not allowed.')
    try {
      await setAudioModeAsync({ allowsRecording: true, playsInSilentMode: true })
      await recorder.prepareToRecordAsync()
      recorder.record()
    } catch (err) {
      return note(`Microphone failed: ${err instanceof Error ? err.message : String(err)}`)
    }
    const started = Date.now()
    let peak = -160
    setMeter({ level: undefined, peak })
    meterTimer.current = setInterval(() => {
      const level = recorder.getStatus().metering
      if (level !== undefined && level > peak) peak = level
      setMeter({ level, peak })
      if (Date.now() - started > METER_SECONDS * 1000) {
        note(`Microphone: loudest ${Math.round(peak)} dB`)
        void stopMeter()
      }
    }, METER_EVERY_MS)
  }

  useEffect(() => () => void stopMeter(), [stopMeter])

  const speak = (label: string, options: Speech.SpeechOptions = {}) => {
    void Speech.stop()
    Speech.speak(PHRASE, {
      language: 'en-US',
      ...options,
      onStart: () => note(`${label}: started`),
      onDone: () => note(`${label}: finished`),
      onError: (error) => note(`${label}: error ${String(error)}`),
    })
  }

  const setSilentMode = async (playsInSilentMode: boolean) => {
    try {
      await setAudioModeAsync({ playsInSilentMode })
      note(`Audio mode set: play in silent mode ${playsInSilentMode ? 'ON' : 'OFF'}`)
    } catch (err) {
      note(`Audio mode failed: ${err instanceof Error ? err.message : String(err)}`)
    }
  }

  return (
    <SafeAreaView style={{ flex: 1, backgroundColor: colors.background }} edges={['bottom', 'left', 'right']}>
      <ScrollView contentContainerClassName="p-4 gap-3">
        <Heading>Live numbers</Heading>
        {live.stats ? (
          statsLines(live.stats).map((line) => <Line key={line}>{line}</Line>)
        ) : (
          <Line>The camera is not streaming.</Line>
        )}
        {live.minutes.map((line) => (
          <Line key={line}>{line}</Line>
        ))}
        {live.config ? <Line>{live.config}</Line> : null}
        <Line>{live.lastQuestion ? `Last question: ${live.lastQuestion}` : 'No question asked yet.'}</Line>

        <Heading>Microphone level</Heading>
        <Line>
          Speech counts from {levelDb} dB (Settings: microphone level). Start, stay quiet a few seconds, then speak.
        </Line>
        <BigButton
          label={meter ? 'Stop microphone test' : 'Start microphone test'}
          hint={`Shows the microphone level for up to ${METER_SECONDS} seconds. Nothing is recorded or sent.`}
          onPress={() => void startMeter()}
        />
        {meter && (
          <Text className="text-title font-bold text-text" accessibilityLiveRegion="polite">
            {describeLevel(meter.level, levelDb)} · loudest {Math.round(meter.peak)} dB
          </Text>
        )}

        <Heading>Speech</Heading>
        <BigButton label="1. Speak, default" onPress={() => speak('Default')} />
        <BigButton
          label="2. Speak, app audio session"
          hint="Speech uses this app's audio session"
          onPress={() => speak('App session', { useApplicationAudioSession: true })}
        />
        <BigButton
          label="3. Speak, separate audio session"
          hint="The system manages a separate session for speech"
          onPress={() => speak('Separate session', { useApplicationAudioSession: false })}
        />
        <BigButton label="Stop speaking" onPress={() => void Speech.stop()} />

        <Heading>Audio mode</Heading>
        <BigButton label="Play in silent mode: ON" onPress={() => void setSilentMode(true)} />
        <BigButton label="Play in silent mode: OFF" onPress={() => void setSilentMode(false)} />

        <Heading>Cues</Heading>
        <BigButton label="Start sound" onPress={() => playSound('start')} />
        <BigButton label="Stop sound" onPress={() => playSound('stop')} />
        <BigButton label="Problem sound" onPress={() => playSound('error')} />
        <BigButton label="Listening sound (rising)" onPress={() => playSound('listen')} />
        <BigButton label="Sent sound (falling)" onPress={() => playSound('sent')} />
        <BigButton
          label="Haptic tap"
          hint="Works only while the camera is stopped: press Stop on the main screen first"
          onPress={() => haptic('start')}
        />

        <Heading>Log</Heading>
        {log.map((line) => (
          <Line key={line}>{line}</Line>
        ))}
      </ScrollView>
    </SafeAreaView>
  )
}

function Heading({ children }: { children: ReactNode }) {
  return (
    <Text className="text-title font-extrabold text-text mt-3" accessibilityRole="header">
      {children}
    </Text>
  )
}

function Line({ children }: { children: ReactNode }) {
  return <Text className="text-body text-muted">{children}</Text>
}
