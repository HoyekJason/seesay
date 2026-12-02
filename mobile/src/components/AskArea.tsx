// The Ask area: most of the main screen, one button. Tap to talk (0.8.0, replaces hold-to-talk):
//   Ready / Problem  tap → Listening: VoiceOver says "Listening" first (it must not be
//                    recorded), then the rising tone and the microphone opens.
//   Listening        stops after the set silence once speech was heard, at the time limit, or
//                    on a tap → falling tone → Thinking (the question is uploaded, even after
//                    a quick tap-tap: the server's "I didn't catch that" comes in the answer
//                    voice, 0.9.3). No speech in 5 s → "I didn't hear anything", nothing is sent.
//   Thinking         tap ignored, VoiceOver says "Still thinking". The thinking tone starts
//                    1.5 s after sending.
//   Speaking         the answer is spoken; a tap stops it → Ready.
//   Long press (1.2 s, or the VoiceOver action "Send SOS"), in any state: SOS (0.9.2) — whatever
//                    was going on stops, a spoken 3-2-1 countdown that a tap cancels, then the
//                    alert goes to the dashboard and the app offers to call the keeper.
// The audio steps are unchanged from 0.6–0.7 (see lib/voice.ts): the audio is appended as an
// expo-file-system File, and before speaking the tone is stopped, cues silenced, recording
// turned off and the audio mode set to speaker + silent mode (speakInOrder).
// The states themselves (colour, icon, words, tap rules) are in lib/talk.ts.
import Ionicons from '@expo/vector-icons/Ionicons'
import {
  createAudioPlayer,
  requestRecordingPermissionsAsync,
  setAudioModeAsync,
  useAudioRecorder,
} from 'expo-audio'
import { File, Paths } from 'expo-file-system'
import * as Speech from 'expo-speech'
import { useCallback, useEffect, useImperativeHandle, useReducer, useRef, useState, type Ref } from 'react'
import { AccessibilityInfo, Linking, Pressable, Text, View } from 'react-native'
import { BigButton } from './BigButton'
import { playAnswerAudio, type AnswerPlayback, type SpeechEnd } from '../lib/answerAudio'
import { takeWarningLog } from '../lib/phoneLog'
import { prepareRecording } from '../lib/recording'
import { announce, cue, cuePlayer, silenceCues } from '../lib/cues'
import type { ServerUrls } from '../lib/server'
import type { Settings } from '../lib/settings'
import { createSilenceDetector, MIC_LEVEL_DB, METER_EVERY_MS } from '../lib/silence'
import { sendSos, SOS_LONG_PRESS_MS, sosMessage, startCountdown, telUrl, type Countdown } from '../lib/sos'
import {
  INITIAL_TALK,
  talkHint,
  talkLabel,
  talkLook,
  talkReducer,
  tapAction,
  textDirection,
  type TalkPhase,
} from '../lib/talk'
import { colors } from '../lib/theme'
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
  wording,
  type Marks,
} from '../lib/voice'

/** VoiceOver's "Listening" must finish before the microphone opens; never wait longer. */
const ANNOUNCE_WAIT_MS = 2000

export interface AskAreaHandle {
  /** Same as tapping the area (used by the VoiceOver magic tap). */
  tap: () => void
  /** An SOS countdown or its result is under way (obstacle warnings wait, 0.11.0). */
  sosActive: () => boolean
  /** A question is starting, listening, thinking, or its answer is playing — read now, not
   * after the next render (0.13.3: obstacle warnings stay fully silent then). */
  isBusy: () => boolean
}

interface Props {
  ref?: Ref<AskAreaHandle>
  /** Server URLs from the settings, or null when no address is set. */
  getUrls: () => ServerUrls | null
  /** The current stream's session, so the question is linked to it (may be null). */
  getSessionId: () => string | null
  settings: Settings
  /** Shown as Problem while Ready (e.g. no server address); a tap repeats it. */
  blocker: string | null
  /** Each phase change, so the main screen can hold its own sounds while busy. */
  onPhase?: (phase: TalkPhase) => void
  /** Last question and its timings, for the Tests screen. */
  onResult?: (line: string) => void
  /** A question starts: the main screen cuts any obstacle warning (0.13.3). */
  onQuestionStart?: () => void
}

/** Wait for VoiceOver to finish an announcement (or give up after ANNOUNCE_WAIT_MS). */
function announceAndWait(text: string): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(done, ANNOUNCE_WAIT_MS)
    const sub = AccessibilityInfo.addEventListener('announcementFinished', done)
    function done() {
      clearTimeout(timer)
      sub.remove()
      resolve()
    }
    announce(text)
  })
}

export function AskArea({
  ref,
  getUrls,
  getSessionId,
  settings,
  blocker,
  onPhase,
  onResult,
  onQuestionStart,
}: Props) {
  const recorder = useAudioRecorder(RECORDING_OPTIONS)
  const [talk, dispatch] = useReducer(talkReducer, INITIAL_TALK)
  const [screenReader, setScreenReader] = useState(false)
  const [pressed, setPressed] = useState(false)
  const phaseRef = useRef<TalkPhase>('ready')
  const startingRef = useRef(false)
  const startedAt = useRef(0)
  const meterTimer = useRef<ReturnType<typeof setInterval> | null>(null)
  const playback = useRef<AnswerPlayback | null>(null)
  // Who stopped the answer, for the playback log (0.13.4); null = nobody yet.
  const stopReason = useRef<SpeechEnd | null>(null)
  // SOS (0.9.2): the countdown, then the result with the call offer. While it is shown, an
  // answer that arrives is not spoken (it stays on the dashboard).
  type SosView = { kind: 'countdown'; left: number } | { kind: 'sending' } | { kind: 'sent'; text: string; call: string | null }
  const [sos, setSos] = useState<SosView | null>(null)
  const sosActive = useRef(false)
  const countdown = useRef<Countdown | null>(null)
  const settingsRef = useRef(settings)
  settingsRef.current = settings
  const lang = appLanguage(settings.questionLanguage)
  const words = wording(lang, settings.arabicStyle) // Lebanese style: 'ar-lb' (0.13.2)

  // phaseRef is set by hand right before each step starts (not synced on render): it is the
  // guard that keeps a second tap or a meter tick from running a step twice while the
  // recorder stops. The reducer's state is what is shown.
  useEffect(() => onPhase?.(talk.phase), [talk.phase, onPhase])

  useEffect(() => {
    void AccessibilityInfo.isScreenReaderEnabled().then(setScreenReader)
    const sub = AccessibilityInfo.addEventListener('screenReaderChanged', setScreenReader)
    return () => sub.remove()
  }, [])

  const stopMeter = () => {
    if (meterTimer.current) clearInterval(meterTimer.current)
    meterTimer.current = null
  }

  const fail = useCallback((text: string) => {
    stopMeter()
    phaseRef.current = 'problem'
    dispatch({ type: 'problem', reason: text })
    cue('error')
    announce(text)
  }, [])

  /** Speak with the voice settings (rate, volume). Voice off: VoiceOver reads the text instead
   * (the text is on screen too) and the speech counts as finished at once. */
  const speakText = useCallback((text: string, options: Speech.SpeechOptions) => {
    const { voiceEnabled, speechRate, speechVolume } = settingsRef.current
    if (!voiceEnabled) {
      announce(text)
      options.onStart?.()
      setTimeout(() => options.onDone?.(), 0)
      return
    }
    Speech.speak(text, { ...options, rate: speechRate, volume: speechVolume })
  }, [])

  /** Listening ended without a question: nothing is sent. */
  const nothingHeard = useCallback(async () => {
    stopMeter()
    phaseRef.current = 'thinking' // taps wait ("Still thinking") until the recorder stopped
    try {
      await recorder.stop()
    } catch {
      // already stopped
    }
    await setAudioModeAsync({ allowsRecording: false, playsInSilentMode: true }).catch(() => undefined)
    const text = message('nothingHeard', words)
    phaseRef.current = 'ready'
    dispatch({ type: 'nothing-heard', text })
    cue('stop')
    speakText(text, { language: speechLanguage(lang) })
  }, [lang, recorder, speakText])

  const stopAndSend = useCallback(async () => {
    if (phaseRef.current !== 'listening') return
    stopMeter()
    const marks: Marks = { stopPressed: Date.now() }
    const listenedMs = marks.stopPressed - startedAt.current
    phaseRef.current = 'thinking'
    try {
      await recorder.stop()
    } catch {
      // stop failed: uri below decides
    }
    marks.fileReady = Date.now()
    // A warning phrase iOS left stuck must not hold the audio while we wait (0.13.4).
    await Speech.stop().catch(() => undefined)
    // Speaker, not earpiece, for the answer; still audible on silent.
    await setAudioModeAsync({ allowsRecording: false, playsInSilentMode: true }).catch(() => undefined)
    const uri = recorder.uri
    if (!uri) return nothingHeard()
    const quickTap = listenedMs < MIN_RECORDING_MS
    const urls = getUrls()
    if (!urls) return fail(message('noServer', words))
    cue('sent') // falling tone
    dispatch({ type: 'sent' })
    const thinking = startThinkingTone(
      cuePlayer('thinking'),
      () => announce(message('thinking', words)),
      globalThis,
      () => setAudioModeAsync({ allowsRecording: false, playsInSilentMode: true }),
    )
    const { token, questionLanguage } = settingsRef.current
    try {
      marks.requestSent = Date.now()
      const answer = await askByVoice(urls, token, {
        uri,
        sessionId: getSessionId(),
        language: questionLanguage,
        tts: settingsRef.current.voiceEnabled, // ElevenLabs voice only when the app speaks
      })
      marks.responseReceived = Date.now()
      phaseRef.current = 'speaking'
      stopReason.current = null
      dispatch({ type: 'answer', text: answer.answer })
      let reported = false
      const finish = () => {
        // Timings are sent once, whether the answer ended or was stopped with a tap.
        if (!reported) {
          reported = true
          // Playback log (0.13.4): the warnings since the last answer go with these timings.
          const warningLog = takeWarningLog()
          const timings = { ...clientTimings(marks), ...(warningLog.length ? { warnings: warningLog } : {}) }
          onResult?.(`“${answer.question}” → ${describeTimings(timings)}`)
          void sendTimings(urls, token, answer.answer_id, timings).catch(() => undefined)
        }
        if (phaseRef.current === 'speaking') {
          phaseRef.current = 'ready'
          dispatch({ type: 'done' })
        }
      }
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
        speak: () => {
          // The phone's own voice: the fallback, and the only voice without ElevenLabs audio.
          const speakOwnVoice = () =>
            speakText(answer.answer, {
              language: speechLanguage(answer.language),
              onStart: () => {
                marks.speechStarted = Date.now()
              },
              onDone: () => {
                marks.speechDone = Date.now()
                marks.speechEnd = 'finished'
                finish()
              },
              onStopped: () => {
                marks.speechDone = Date.now()
                marks.speechEnd = stopReason.current ?? 'tap'
                finish()
              },
              onError: () => {
                marks.speechEnd = 'error'
                finish()
              },
            })
          const { voiceEnabled, speechRate, speechVolume } = settingsRef.current
          if (sosActive.current) {
            marks.speechEnd = 'sos'
            return finish() // an SOS is under way: not spoken
          }
          if (!answer.audio_base64 || !voiceEnabled) return speakOwnVoice()
          // ElevenLabs (0.9.1): play the MP3; no sound in 3 s or any error -> own voice.
          playback.current = playAnswerAudio({
            base64: answer.audio_base64,
            writeFile: (bytes) => {
              const file = new File(Paths.cache, `answer-${answer.answer_id}.mp3`)
              if (!file.exists) file.create()
              file.writeSync(bytes)
              return file.uri
            },
            createPlayer: (fileUri) => createAudioPlayer(fileUri),
            rate: speechRate,
            volume: speechVolume,
            onStart: () => {
              marks.speechStarted = Date.now()
            },
            onDone: (end) => {
              playback.current = null
              marks.speechDone = Date.now()
              marks.speechEnd = end.reason
              marks.audioS = end.audioS
              marks.audioPositionS = end.positionS
              marks.iosPaused = end.iosPaused
              finish()
            },
            onFail: () => {
              playback.current = null
              speakOwnVoice()
            },
          })
        },
      })
    } catch (err) {
      await thinking.stop()
      // A quick tap-tap the server could not read (too short to decode): not a failure.
      if (quickTap) return nothingHeard()
      fail(`${message('failed', words)} ${err instanceof Error ? err.message : ''}`.trim())
    }
  }, [fail, getSessionId, getUrls, lang, nothingHeard, onResult, recorder, speakText])

  const startListening = useCallback(async () => {
    if (startingRef.current) return
    if (!getUrls()) return fail(message('noServer', words))
    startingRef.current = true
    try {
      onQuestionStart?.() // an obstacle warning stops at once (speech cut, beep silenced)
      silenceCues()
      void Speech.stop() // a new question interrupts the previous answer
      const permission = await requestRecordingPermissionsAsync()
      if (!permission.granted) return fail(message('noMic', words))
      // VoiceOver first, so its voice is not recorded or taken for speech.
      if (screenReader) await announceAndWait(message('listening', words))
      // Release whatever may still hold the audio session, allow recording, prepare (one
      // retry after resetting the audio mode) — lib/recording.ts, 0.13.3.
      await prepareRecording({
        stopPlayback: () => {
          playback.current?.stop('new-question')
          playback.current = null
        },
        stopSpeech: () => Speech.stop(),
        isRecording: () => recorder.isRecording,
        stopRecorder: () => recorder.stop(),
        setRecordingMode: (on) => setAudioModeAsync({ allowsRecording: on, playsInSilentMode: true }),
        prepare: () => recorder.prepareToRecordAsync(),
        wait: (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
      })
      cue('listen') // rising tone; the detector ignores its first 300 ms
      recorder.record()
    } catch (err) {
      // Back to playback, so later sounds do not stay on the recording (earpiece) route.
      await setAudioModeAsync({ allowsRecording: false, playsInSilentMode: true }).catch(() => undefined)
      return fail(`${message('failed', words)} ${err instanceof Error ? err.message : ''}`.trim())
    } finally {
      startingRef.current = false
    }
    startedAt.current = Date.now()
    phaseRef.current = 'listening'
    dispatch({ type: 'listening' })
    const { silenceMs, micLevel, maxQuestionMs } = settingsRef.current
    const found = createSilenceDetector({
      silenceMs,
      levelDb: MIC_LEVEL_DB[micLevel],
      maxMs: Math.min(maxQuestionMs, MAX_RECORDING_MS),
    })
    stopMeter()
    meterTimer.current = setInterval(() => {
      if (phaseRef.current !== 'listening') return stopMeter()
      let level: number | undefined
      try {
        level = recorder.getStatus().metering
      } catch {
        level = undefined
      }
      const verdict = found.update(Date.now() - startedAt.current, level)
      if (verdict === 'no-speech') void nothingHeard()
      else if (verdict !== 'keep') void stopAndSend()
    }, METER_EVERY_MS)
  }, [fail, getUrls, lang, nothingHeard, recorder, screenReader, stopAndSend])

  const tap = useCallback(() => {
    if (phaseRef.current === 'ready' && blocker) {
      cue('error')
      announce(blocker)
      return
    }
    switch (tapAction(phaseRef.current)) {
      case 'listen':
        void startListening()
        break
      case 'send':
        void stopAndSend()
        break
      case 'stop-speech':
        stopReason.current = 'tap'
        if (!playback.current?.stop('tap')) void Speech.stop() // either voice → Ready, timings sent
        announce(message('stopped', words))
        break
      case 'still-thinking':
        announce(message('stillThinking', words))
        break
    }
  }, [blocker, lang, startListening, stopAndSend])

  // Arabic (0.12.0) only for what is spoken or announced; screen labels stay English.
  const sosText = (fr: string, en: string, ar: string = en, lb: string = ar) =>
    words === 'fr' ? fr : words === 'ar-lb' ? lb : words === 'ar' ? ar : en

  /** Long press: stop whatever is going on and start the 3-2-1 countdown. */
  const startSos = useCallback(async () => {
    if (sosActive.current) return
    sosActive.current = true
    stopMeter()
    if (phaseRef.current === 'listening') {
      phaseRef.current = 'ready'
      try {
        await recorder.stop() // the question being recorded is dropped
      } catch {
        // already stopped
      }
      dispatch({ type: 'nothing-heard', text: '' })
    }
    stopReason.current = 'sos'
    playback.current?.stop('sos')
    void Speech.stop()
    await setAudioModeAsync({ allowsRecording: false, playsInSilentMode: true }).catch(() => undefined)
    cue('error')
    countdown.current = startCountdown(
      (left) => {
        setSos({ kind: 'countdown', left })
        const line =
          left === 3
            ? sosText(
                `SOS dans ${left}. Touchez pour annuler.`,
                `SOS in ${left}. Tap to cancel.`,
                `طوارئ خلال ${left}. المس للإلغاء.`,
                `طوارئ بعد ${left}. كبس لتلغي.`,
              )
            : String(left)
        void Speech.stop()
        speakText(line, { language: speechLanguage(lang) })
      },
      () => {
        countdown.current = null
        setSos({ kind: 'sending' })
        const { token, keeperName, keeperPhone } = settingsRef.current
        void sendSos(getUrls(), token, getSessionId()).then((result) => {
          const call = telUrl(keeperPhone)
          const text = sosMessage(result, keeperName, call !== null, words)
          setSos({ kind: 'sent', text, call })
          if (!result.sent) cue('error')
          void Speech.stop()
          speakText(text, { language: speechLanguage(lang) })
        })
      },
    )
  }, [getSessionId, getUrls, lang, recorder, speakText]) // eslint-disable-line react-hooks/exhaustive-deps

  const endSos = useCallback(() => {
    countdown.current?.cancel()
    countdown.current = null
    sosActive.current = false
    setSos(null)
  }, [])

  const cancelSos = useCallback(() => {
    endSos()
    void Speech.stop()
    const text = sosText('SOS annulé.', 'SOS cancelled.', 'أُلغي تنبيه الطوارئ.', 'تلغى تنبيه الطوارئ.')
    announce(text)
    speakText(text, { language: speechLanguage(lang) })
  }, [endSos, lang, speakText]) // eslint-disable-line react-hooks/exhaustive-deps

  const callKeeper = useCallback((url: string) => {
    void Linking.openURL(url).catch(() => announce(sosText("L'appel n'a pas pu être lancé.", 'The call could not be started.', 'تعذّر بدء الاتصال.', 'ما زبط الاتصال.')))
  }, [lang]) // eslint-disable-line react-hooks/exhaustive-deps

  useImperativeHandle(
    ref,
    () => ({
      tap: sosActive.current ? cancelSos : tap,
      sosActive: () => sosActive.current,
      isBusy: () =>
        startingRef.current ||
        playback.current !== null ||
        phaseRef.current === 'listening' ||
        phaseRef.current === 'thinking' ||
        phaseRef.current === 'speaking',
    }),
    [tap, cancelSos],
  )

  useEffect(
    () => () => {
      stopMeter()
      countdown.current?.cancel()
    },
    [],
  )

  // SOS sent: the result and the call offer as two real buttons (reachable with VoiceOver).
  if (sos?.kind === 'sent') {
    const who = settings.keeperName.trim() || sosText('le contact', 'contact')
    return (
      <View className="items-stretch justify-center rounded-card px-5 py-6 gap-4" style={{ flex: 1, backgroundColor: colors.problem }}>
        <Text className="text-state font-extrabold text-center text-onState" accessibilityRole="header" maxFontSizeMultiplier={1.5}>
          SOS
        </Text>
        <Text className="text-lead font-bold text-center text-onState" accessibilityLiveRegion="assertive">
          {sos.text}
        </Text>
        {sos.call && (
          <BigButton
            label={sosText(`Appeler ${who}`, `Call ${who}`)}
            hint={sosText('Ouvre l’appel téléphonique', 'Opens the phone call')}
            color={colors.background}
            height={120}
            onPress={() => callKeeper(sos.call as string)}
          />
        )}
        <BigButton label={sosText('Terminé', 'Done')} color={colors.panel} onPress={endSos} />
      </View>
    )
  }

  // SOS countdown or sending: the whole area is the cancel button (a tap cancels).
  if (sos) {
    const counting = sos.kind === 'countdown'
    const line = counting
      ? sosText(`SOS dans ${sos.left}. Touchez pour annuler.`, `SOS in ${sos.left}. Tap to cancel.`)
      : sosText('Envoi de l’alerte…', 'Sending the alert…')
    return (
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={line}
        accessibilityHint={counting ? sosText('Annule le SOS', 'Cancels the SOS') : undefined}
        onPress={counting ? cancelSos : undefined}
        className="items-center justify-center rounded-card px-5 py-6 gap-3"
        style={{ flex: 1, backgroundColor: colors.problem }}
      >
        <Ionicons name="alert-circle" size={96} color={colors.onState} accessible={false} />
        <Text className="text-state font-extrabold text-center text-onState" maxFontSizeMultiplier={1.5}>
          {counting ? `SOS ${sos.left}` : 'SOS'}
        </Text>
        <Text className="text-lead font-bold text-center text-onState">{line}</Text>
      </Pressable>
    )
  }

  // A blocker (no server address) shows as Problem while nothing else is happening.
  const shown = talk.phase === 'ready' && blocker ? { phase: 'problem' as const, detail: blocker } : talk
  const look = talkLook(shown.phase, lang)
  const detail = shown.detail
  // A plain style object (never a function of `pressed`): NativeWind drops function styles on
  // components with a className, which left this area black on the iPhone (0.8.0).
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={talkLabel(shown, words)}
      accessibilityHint={`${talkHint(shown.phase, words)}. ${sosText('Appui long : SOS', 'Long press: SOS', 'ضغطة طويلة: طوارئ', 'كبسة طويلة: طوارئ')}`}
      accessibilityState={{ busy: shown.phase === 'thinking' }}
      accessibilityActions={[{ name: 'sos', label: sosText('Envoyer un SOS', 'Send SOS', 'إرسال تنبيه طوارئ', 'بعات تنبيه طوارئ') }]}
      onAccessibilityAction={(event) => {
        if (event.nativeEvent.actionName === 'sos') void startSos()
      }}
      onPress={tap}
      onLongPress={() => void startSos()}
      delayLongPress={SOS_LONG_PRESS_MS}
      onPressIn={() => setPressed(true)}
      onPressOut={() => setPressed(false)}
      className="items-center justify-center rounded-card px-5 py-6 gap-3"
      style={{ flex: 1, backgroundColor: look.color, opacity: pressed ? 0.85 : 1 }}
    >
      <Ionicons name={look.icon} size={96} color={colors.onState} accessible={false} />
      <Text
        className="text-state font-extrabold text-center text-onState"
        maxFontSizeMultiplier={1.5}
        numberOfLines={2}
        adjustsFontSizeToFit
      >
        {look.word}
      </Text>
      {detail ? (
        <Text
          className="text-lead font-semibold text-center text-onState"
          numberOfLines={8}
          adjustsFontSizeToFit
          style={{ writingDirection: textDirection(detail) }}
        >
          {detail}
        </Text>
      ) : null}
      <Text className="text-lead font-bold text-center text-onState">{look.line}</Text>
    </Pressable>
  )
}
