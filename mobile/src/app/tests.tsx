// Test tools for the things only a real iPhone can answer:
//   - does speech play with the ring/silent switch on silent?
//   - does setting the audio mode to "play in silent mode" change that?
//   - does it matter whether speech uses the app's audio session?
//   - do the sound cues and the haptic taps work (haptics: the camera is NOT active here)?
// Nothing here is used by the stream; the voice features come in a later module.
import { setAudioModeAsync } from 'expo-audio'
import * as Speech from 'expo-speech'
import { useState } from 'react'
import { ScrollView, StyleSheet, Text } from 'react-native'
import { SafeAreaView } from 'react-native-safe-area-context'
import { BigButton } from '../components/BigButton'
import { haptic, playSound } from '../lib/cues'
import { colors, sizes } from '../lib/theme'

const PHRASE = 'This is a speech test. If you hear this, speech is working.'

export default function TestsScreen() {
  const [log, setLog] = useState<string[]>([
    'Flip the ring/silent switch to silent, then try the speech buttons in order and note which ones you hear.',
  ])
  const note = (line: string) => setLog((lines) => [`${new Date().toLocaleTimeString()}  ${line}`, ...lines].slice(0, 12))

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
    <SafeAreaView style={styles.screen} edges={['bottom', 'left', 'right']}>
      <ScrollView contentContainerStyle={styles.content}>
        <Text style={styles.heading} accessibilityRole="header">
          Speech
        </Text>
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
        <BigButton label="Stop speaking" color={colors.stop} onPress={() => void Speech.stop()} />

        <Text style={styles.heading} accessibilityRole="header">
          Audio mode
        </Text>
        <BigButton label="Play in silent mode: ON" color={colors.panel} style={styles.outlined} onPress={() => void setSilentMode(true)} />
        <BigButton label="Play in silent mode: OFF" color={colors.panel} style={styles.outlined} onPress={() => void setSilentMode(false)} />

        <Text style={styles.heading} accessibilityRole="header">
          Cues
        </Text>
        <BigButton label="Start sound" color={colors.panel} style={styles.outlined} onPress={() => playSound('start')} />
        <BigButton label="Stop sound" color={colors.panel} style={styles.outlined} onPress={() => playSound('stop')} />
        <BigButton label="Problem sound" color={colors.panel} style={styles.outlined} onPress={() => playSound('error')} />
        <BigButton label="Haptic tap" color={colors.panel} style={styles.outlined} onPress={() => haptic('start')} />

        <Text style={styles.heading} accessibilityRole="header">
          Log
        </Text>
        {log.map((line) => (
          <Text key={line} style={styles.line}>
            {line}
          </Text>
        ))}
      </ScrollView>
    </SafeAreaView>
  )
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.background },
  content: { padding: 16, gap: 12 },
  heading: { color: colors.text, fontSize: sizes.title, fontWeight: '700', marginTop: 12 },
  outlined: { borderWidth: 1, borderColor: colors.border },
  line: { color: colors.muted, fontSize: 16 },
})
