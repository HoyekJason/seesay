// The question button: hold to talk, release to send. With VoiceOver running a hold gesture is
// unreliable, so the same button becomes tap to start, tap again to send.
//
// Sound cues: a rising tone when listening starts, a falling tone when the question is sent
// (haptics do not fire on iOS while the camera is active). The answer is spoken with
// expo-speech in the answer's language. Recording is switched off in the audio session before
// speaking: while recording is allowed, iOS plays sound through the earpiece instead of the
// speaker. "Play in silent mode" stays on so the answer is heard with the silent switch on.
// No answer 1.5 s after sending: a soft "thinking" tone repeats until the answer arrives or
// fails, and VoiceOver says "Thinking" once.
import {
  requestRecordingPermissionsAsync,
  setAudioModeAsync,
  useAudioRecorder,
} from 'expo-audio'
import * as Speech from 'expo-speech'
import { useCallback, useEffect, useRef, useState } from 'react'
import { AccessibilityInfo, Pressable, StyleSheet, Text } from 'react-native'
import { announce, cue, cuePlayer, silenceCues } from '../lib/cues'
import type { ServerUrls } from '../lib/server'
import type { QuestionLanguage } from '../lib/settings'
import { colors, sizes } from '../lib/theme'
import {
  appLanguage,
  askByVoice,
  clientTimings,
  describeTimings,
  MAX_RECORDING_MS,
  message,
  MIN_RECORDING_MS,
  RECORDING_OPTIONS,
  sendTimings,
  speechLanguage,
  speakInOrder,
  startThinkingTone,
  type Marks,
} from '../lib/voice'

type Phase = 'idle' | 'listening' | 'sending' | 'speaking'

interface Props {
  /** Server URLs from the settings, or null when no address is set. */
  getUrls: () => ServerUrls | null
  token: string
  /** The current stream's session, so the question is linked to it (may be null). */
  getSessionId: () => string | null
  language: QuestionLanguage
  /** Show a status line (the main screen's), with a tone. */
  onStatus: (text: string, tone: 'ok' | 'wait' | 'bad') => void
  /** Last question's question, answer and timings, for the details area. */
  onResult: (line: string) => void
  height?: number
}

export function TalkButton({ getUrls, token, getSessionId, language, onStatus, onResult, height = sizes.mainButton }: Props) {
  const recorder = useAudioRecorder(RECORDING_OPTIONS)
  const [phase, setPhase] = useState<Phase>('idle')
  const [screenReader, setScreenReader] = useState(false)
  const phaseRef = useRef<Phase>('idle')
  const startedAt = useRef(0)
  const limitTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const lang = appLanguage(language)

  const setPhaseBoth = (next: Phase) => {
    phaseRef.current = next
    setPhase(next)
  }

  useEffect(() => {
    void AccessibilityInfo.isScreenReaderEnabled().then(setScreenReader)
    const sub = AccessibilityInfo.addEventListener('screenReaderChanged', setScreenReader)
    return () => sub.remove()
  }, [])

  const fail = useCallback(
    (text: string) => {
      setPhaseBoth('idle')
      onStatus(text, 'bad')
      cue('error')
      announce(text)
    },
    [onStatus],
  )

  const startListening = useCallback(async () => {
    if (phaseRef.current === 'listening' || phaseRef.current === 'sending') return
    if (!getUrls()) return fail(message('noServer', lang))
    void Speech.stop() // a new question interrupts the previous answer
    const permission = await requestRecordingPermissionsAsync()
    if (!permission.granted) return fail(message('noMic', lang))
    try {
      await setAudioModeAsync({ allowsRecording: true, playsInSilentMode: true })
      cue('listen')
      await recorder.prepareToRecordAsync()
      recorder.record()
    } catch (err) {
      return fail(`${message('failed', lang)} ${err instanceof Error ? err.message : ''}`)
    }
    startedAt.current = Date.now()
    setPhaseBoth('listening')
    onStatus(message('listening', lang), 'ok') // not announced: it would be recorded
    limitTimer.current = setTimeout(() => void stopAndSend(), MAX_RECORDING_MS)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fail, getUrls, lang, onStatus, recorder])

  const stopAndSend = useCallback(async () => {
    if (phaseRef.current !== 'listening') return
    if (limitTimer.current) clearTimeout(limitTimer.current)
    const marks: Marks = { stopPressed: Date.now() }
    const heldMs = marks.stopPressed - startedAt.current
    setPhaseBoth('sending')
    try {
      await recorder.stop()
    } catch {
      // stop failed: uri below decides
    }
    marks.fileReady = Date.now()
    // Speaker, not earpiece, for the answer; still audible on silent.
    await setAudioModeAsync({ allowsRecording: false, playsInSilentMode: true }).catch(() => undefined)
    const uri = recorder.uri
    if (heldMs < MIN_RECORDING_MS || !uri) {
      setPhaseBoth('idle')
      onStatus(message('tooShort', lang), 'wait')
      cue('error')
      Speech.speak(message('tooShort', lang), { language: speechLanguage(lang) })
      return
    }
    cue('sent')
    onStatus(message('sending', lang), 'wait')
    const urls = getUrls()
    if (!urls) return fail(message('noServer', lang))
    const thinking = startThinkingTone(cuePlayer('thinking'), () =>
      announce(message('thinking', lang)),
    )
    try {
      marks.requestSent = Date.now()
      const answer = await askByVoice(urls, token, { uri, sessionId: getSessionId(), language })
      marks.responseReceived = Date.now()
      setPhaseBoth('speaking')
      onStatus(answer.answer, answer.status === 'ok' ? 'ok' : 'wait')
      // Nothing may touch the audio once the answer starts: tone off, recording off, audio
      // mode set — each finished — and only then speak (see speakInOrder).
      await speakInOrder({
        stopTone: async () => {
          await thinking.stop()
          silenceCues()
        },
        stopRecording: async () => {
          if (recorder.isRecording) await recorder.stop()
        },
        setAudioMode: () => setAudioModeAsync({ allowsRecording: false, playsInSilentMode: true }),
        speak: () =>
          Speech.speak(answer.answer, {
            language: speechLanguage(answer.language),
            onStart: () => {
              marks.speechStarted = Date.now()
            },
            onDone: () => {
              marks.speechDone = Date.now()
              const timings = clientTimings(marks)
              onResult(`“${answer.question}” → ${describeTimings(timings)}`)
              void sendTimings(urls, token, answer.answer_id, timings).catch(() => undefined)
              if (phaseRef.current === 'speaking') setPhaseBoth('idle')
            },
            onStopped: () => {
              if (phaseRef.current === 'speaking') setPhaseBoth('idle')
            },
            onError: () => {
              if (phaseRef.current === 'speaking') setPhaseBoth('idle')
            },
          }),
      })
    } catch (err) {
      await thinking.stop()
      fail(`${message('failed', lang)} ${err instanceof Error ? err.message : ''}`.trim())
    }
  }, [fail, getSessionId, getUrls, lang, language, onResult, onStatus, recorder, token])

  useEffect(
    () => () => {
      if (limitTimer.current) clearTimeout(limitTimer.current)
    },
    [],
  )

  const listening = phase === 'listening'
  const label = listening ? (screenReader ? 'Send question' : 'Listening… release to send') : phase === 'sending' ? 'Sending…' : 'Ask a question'
  const hint = screenReader
    ? listening
      ? 'Double-tap to send your question'
      : 'Double-tap to start listening, then double-tap again to send'
    : 'Hold while you speak, release to send'

  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityHint={hint}
      accessibilityState={{ busy: phase === 'sending' }}
      // VoiceOver: tap to start, tap again to send. Otherwise: hold to talk.
      onPress={screenReader ? () => void (listening ? stopAndSend() : startListening()) : undefined}
      onPressIn={screenReader ? undefined : () => void startListening()}
      onPressOut={screenReader ? undefined : () => void stopAndSend()}
      style={({ pressed }) => [
        styles.button,
        { minHeight: height, backgroundColor: listening ? colors.stop : colors.accent, opacity: pressed && !listening ? 0.8 : 1 },
      ]}
    >
      <Text style={styles.label}>{label}</Text>
    </Pressable>
  )
}

const styles = StyleSheet.create({
  button: { borderRadius: sizes.radius, alignItems: 'center', justifyContent: 'center', padding: 12 },
  label: { color: colors.text, fontSize: 34, fontWeight: '700', textAlign: 'center' },
})
