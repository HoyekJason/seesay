// Main screen (0.8.0), built for a blind user:
//   - top strip: a small camera preview, the camera's state, and Stop / Start camera;
//   - the Ask area: most of the screen, tap to talk (components/AskArea.tsx);
//   - Settings and Tests.
// Streaming starts by itself when the screen opens (and again when coming back from
// Settings), unless the user pressed Stop. Technical numbers are on the Tests screen.
// Every state change is announced (VoiceOver) with a sound; while a question is being asked
// or answered the stream's sounds and announcements are held, so they are not recorded and
// cannot cut the answer off. A two-finger double-tap (VoiceOver magic tap) = tap the Ask area.
// The shutter sound and the capture animation are switched off.
import Ionicons from '@expo/vector-icons/Ionicons'
import { CameraView, useCameraPermissions } from 'expo-camera'
import { activateKeepAwakeAsync, deactivateKeepAwake } from 'expo-keep-awake'
import { useFocusEffect, useRouter } from 'expo-router'
import { setAudioModeAsync } from 'expo-audio'
import * as Speech from 'expo-speech'
import { useCallback, useEffect, useRef, useState } from 'react'
import { AccessibilityInfo, Text, View } from 'react-native'
import { SafeAreaView } from 'react-native-safe-area-context'
import { AskArea, type AskAreaHandle } from '../components/AskArea'
import { BigButton } from '../components/BigButton'
import { announce, cue, playSound } from '../lib/cues'
import { warningToSay, type ObstacleWarning } from '../lib/obstacles'
import { WarningSpeaker } from '../lib/warningSpeaker'
import { logWarning } from '../lib/phoneLog'
import { setLiveStats } from '../lib/liveStats'
import { applyChanges, reportOf } from '../lib/remoteSettings'
import { StillPublisher, type Picture, type PublisherState, type PublisherStats } from '../lib/publisher'
import { parseServerAddress } from '../lib/server'
import { DEFAULT_SETTINGS, loadSettings, savePictureSizes, saveSettings, type Settings } from '../lib/settings'
import { isBusy, type TalkPhase } from '../lib/talk'
import { colors, sizes } from '../lib/theme'
import { appLanguage, message, speechLanguage, wording } from '../lib/voice'

const KEEP_AWAKE_TAG = 'streaming'

type Tone = 'ok' | 'wait' | 'bad'

function describeState(state: PublisherState): { message: string; tone: Tone } {
  switch (state.kind) {
    case 'starting':
      return { message: `${state.message}.`, tone: 'wait' }
    case 'connecting':
      return { message: state.attempt > 0 ? 'Reconnecting.' : 'Connecting to the server.', tone: 'wait' }
    case 'live':
      return { message: 'Camera live.', tone: 'ok' }
    case 'reconnecting':
      return {
        message: `Connection lost. Trying again in ${Math.round(state.delayMs / 1000)} seconds.`,
        tone: 'bad',
      }
    case 'stopped':
      return state.reason
        ? { message: `Camera stopped. ${state.reason}`, tone: 'bad' }
        : { message: 'Camera stopped.', tone: 'wait' }
  }
}

const TONE_ICON: Record<Tone, 'videocam' | 'sync' | 'alert-circle'> = {
  ok: 'videocam',
  wait: 'sync',
  bad: 'alert-circle',
}
const TONE_COLOR: Record<Tone, string> = { ok: colors.speaking, wait: colors.text, bad: colors.problem }

export default function MainScreen() {
  const router = useRouter()
  const [permission, requestPermission] = useCameraPermissions()
  const [settings, setSettings] = useState<Settings>(DEFAULT_SETTINGS)
  const [loaded, setLoaded] = useState(false)
  const [running, setRunning] = useState(false)
  const [camera, setCamera] = useState<{ message: string; tone: Tone }>({ message: 'Camera starting.', tone: 'wait' })
  const [focused, setFocused] = useState(true)
  const [toTests, setToTests] = useState(false)
  const [cameraReadyState, setCameraReadyState] = useState(false)

  const cameraRef = useRef<CameraView>(null)
  const cameraReady = useRef(false)
  const askRef = useRef<AskAreaHandle>(null)
  const publisherRef = useRef<StillPublisher | null>(null)
  const settingsRef = useRef(settings)
  const lastKind = useRef<PublisherState['kind'] | null>(null)
  const minuteMark = useRef({ minute: 0, acked: 0 })
  const minutes = useRef<string[]>([])
  /** Stop was pressed: no automatic start until Start is pressed. */
  const userStopped = useRef(false)
  const busy = useRef(false)

  // Reload the settings whenever this screen comes back into view (after Settings).
  useFocusEffect(
    useCallback(() => {
      setFocused(true)
      setToTests(false)
      void loadSettings().then((next) => {
        settingsRef.current = next
        setSettings(next)
        setLoaded(true)
        // Changed in the Settings screen: the dashboard shows the new values.
        publisherRef.current?.sendJson({ type: 'settings', settings: reportOf(next) })
        setLiveStats({
          config: `Server: ${next.serverAddress || 'not set'} · picture ${next.pictureSize || 'default'} · quality ${next.quality}`,
        })
      })
      return () => setFocused(false)
    }, []),
  )

  /** Camera line + (unless a question is busy) announcement and sound. */
  const report = useCallback((text: string, tone: Tone, sound?: 'start' | 'stop' | 'error') => {
    setCamera({ message: text, tone })
    if (busy.current) return
    announce(text)
    if (sound) cue(sound)
  }, [])

  const onPhase = useCallback((phase: TalkPhase) => {
    busy.current = isBusy(phase)
  }, [])

  const takePicture = useCallback(async (): Promise<Picture> => {
    const view = cameraRef.current
    if (!view || !cameraReady.current) throw new Error('camera not ready')
    const { quality, skipProcessing } = settingsRef.current
    const picture = await view.takePictureAsync({
      base64: true,
      quality,
      shutterSound: false, // no shutter sound
      skipProcessing,
    })
    if (!picture?.base64) throw new Error('no picture')
    return { base64: picture.base64, width: picture.width, height: picture.height }
  }, [])

  const onState = useCallback(
    (state: PublisherState) => {
      const { message: text, tone } = describeState(state)
      // Announce and cue once per change of state, not on every repeat.
      if (state.kind !== lastKind.current || state.kind === 'stopped') {
        const sound =
          state.kind === 'live'
            ? 'start'
            : state.kind === 'reconnecting'
              ? 'error'
              : state.kind === 'stopped'
                ? state.reason
                  ? 'error'
                  : 'stop'
                : undefined
        report(text, tone, sound)
      } else {
        setCamera({ message: text, tone })
      }
      lastKind.current = state.kind
      if (state.kind === 'stopped') {
        publisherRef.current = null
        setRunning(false)
        deactivateKeepAwake(KEEP_AWAKE_TAG)
      }
    },
    [report],
  )

  const onStats = useCallback((next: PublisherStats) => {
    // One line per finished minute: the rate in the first and in the last minute of a long run
    // shows whether the phone slows down.
    const minute = Math.floor(next.secondsRunning / 60)
    if (minute > minuteMark.current.minute) {
      const count = next.acked - minuteMark.current.acked
      const line = `Minute ${minute}: ${(count / 60).toFixed(2)} pictures per second, ${Math.round(next.meanBytes / 1024)} kB each`
      minuteMark.current = { minute, acked: next.acked }
      minutes.current = [...minutes.current, line].slice(-12)
      setLiveStats({ stats: next, minutes: minutes.current })
    } else {
      setLiveStats({ stats: next })
    }
  }, [])

  /**
   * Obstacle warning from the server (0.11.0): a distinct sound, then the short phrase in the
   * app's language — read by VoiceOver when it runs, else spoken by the phone's voice. Never
   * while a question is asked or answered or during an SOS; then it is simply dropped (it is
   * about now, so it is not worth saying late).
   */
  // Busy = asking or answering, read from the Ask area's own refs (not the last render), or SOS.
  const warningBusy = useCallback(
    () => busy.current || askRef.current?.isBusy() === true || askRef.current?.sosActive() === true,
    [],
  )
  // One warning at a time; the beep ends before the phrase starts (lib/warningSpeaker.ts).
  const warnings = useRef(
    new WarningSpeaker({
      isBusy: warningBusy,
      setPlaybackMode: () => setAudioModeAsync({ allowsRecording: false, playsInSilentMode: true }).catch(() => undefined),
      playBeep: () => playSound('obstacle'),
      screenReader: () => AccessibilityInfo.isScreenReaderEnabled().catch(() => false),
      announceQueued: (text) => AccessibilityInfo.announceForAccessibilityWithOptions(text, { queue: true }),
      speak: (text, done) => {
        const { questionLanguage, speechRate, speechVolume } = settingsRef.current
        Speech.speak(text, {
          language: speechLanguage(appLanguage(questionLanguage)),
          rate: speechRate,
          volume: speechVolume,
          onDone: done,
          onStopped: done,
          onError: done,
        })
      },
      stopSpeech: () => void Speech.stop(),
      isSpeaking: () => Speech.isSpeakingAsync(), // 0.13.4: never start on top of a phrase
      rate: () => settingsRef.current.speechRate,
      wait: (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
      onOutcome: (text, outcome) => logWarning(text, outcome), // playback log (0.13.4)
    }),
  ).current

  const stopWarning = useCallback(() => warnings.stop(), [warnings])

  const onObstacle = useCallback(
    (warning: ObstacleWarning) => {
      const current = settingsRef.current
      const lang = appLanguage(current.questionLanguage)
      const text = warningToSay(warning, {
        enabled: current.obstacleWarnings,
        busy: warningBusy(),
        language: wording(lang, current.arabicStyle), // Lebanese phrases with that style
      })
      if (text) void warnings.say(text)
      else logWarning(warning.label, current.obstacleWarnings ? 'busy' : 'warnings-off')
    },
    [warningBusy, warnings],
  )

  /** The dashboard changed settings: apply at once, save, confirm with the values now used. */
  const onSettingsChange = useCallback((id: string, changes: Record<string, unknown>) => {
    const result = applyChanges(settingsRef.current, changes)
    if (!result.ok) {
      publisherRef.current?.sendJson({ type: 'settings.applied', id, error: result.error })
      return
    }
    const next = result.settings
    settingsRef.current = next
    setSettings(next)
    void saveSettings(next).catch(() => undefined)
    publisherRef.current?.sendJson({ type: 'settings.applied', id, settings: reportOf(next) })
    if (!busy.current) announce('Settings changed from the dashboard.')
  }, [])

  const start = useCallback(() => {
    if (publisherRef.current) return
    const urls = parseServerAddress(settingsRef.current.serverAddress)
    if (!urls) {
      setCamera({ message: 'Camera stopped. No server address.', tone: 'bad' })
      return // the Ask area shows the Problem and says what to do
    }
    userStopped.current = false
    lastKind.current = null
    minuteMark.current = { minute: 0, acked: 0 }
    minutes.current = []
    setLiveStats({ stats: null, minutes: [] })
    setRunning(true)
    void activateKeepAwakeAsync(KEEP_AWAKE_TAG)
    const publisher = new StillPublisher({
      urls,
      token: settingsRef.current.token,
      takePicture,
      onState,
      onStats,
      getSettingsReport: () => reportOf(settingsRef.current),
      onSettingsChange,
      onObstacle,
    })
    publisherRef.current = publisher
    void publisher.start()
  }, [onObstacle, onSettingsChange, onState, onStats, takePicture])

  const stop = useCallback(() => {
    userStopped.current = true
    publisherRef.current?.stop()
  }, [])

  // Start by itself: camera allowed and ready, settings loaded, screen in view, not stopped.
  useEffect(() => {
    if (permission?.granted && loaded && focused && cameraReadyState && !userStopped.current) start()
  }, [permission?.granted, loaded, focused, cameraReadyState, settings.serverAddress, start])

  const openSettings = useCallback(() => {
    // The address may change there: stop now, start again on return (unless Stop was pressed).
    const wasStopped = userStopped.current
    publisherRef.current?.stop()
    userStopped.current = wasStopped
    router.push('/settings')
  }, [router])

  const openTests = useCallback(() => {
    setToTests(true) // the stream keeps running so the Tests screen shows live numbers
    router.push('/tests')
  }, [router])

  const getUrls = useCallback(() => parseServerAddress(settingsRef.current.serverAddress), [])
  const getSessionId = useCallback(() => publisherRef.current?.currentSessionId ?? null, [])
  const onResult = useCallback((line: string) => setLiveStats({ lastQuestion: line }), [])

  // Leaving the app or this screen's component stops the stream.
  useEffect(() => () => publisherRef.current?.stop(), [])

  if (!permission) return <View className="flex-1 bg-background" />

  if (!permission.granted) {
    return (
      <SafeAreaView style={{ flex: 1, backgroundColor: colors.background, padding: 16 }} edges={['bottom', 'left', 'right']}>
        <View className="flex-1 justify-center gap-6">
          <Text className="text-title font-bold text-center text-text" accessibilityRole="header">
            The app needs the camera to describe what is in front of you.
          </Text>
          <BigButton
            label="Allow camera"
            hint="Opens the system question for camera access"
            color={colors.ready}
            textColor={colors.onState}
            height={sizes.mainButton}
            onPress={() => void requestPermission()}
          />
        </View>
      </SafeAreaView>
    )
  }

  const lang = appLanguage(settings.questionLanguage)
  const blocker = loaded && !getUrls() ? message('noServer', wording(lang, settings.arabicStyle)) : null
  return (
    // SafeAreaView is not a core component, so it takes a style rather than NativeWind classes.
    <SafeAreaView
      style={{ flex: 1, backgroundColor: colors.background, padding: 12, gap: 12 }}
      edges={['bottom', 'left', 'right']}
      onMagicTap={() => askRef.current?.tap()}
    >
      <View className="flex-row items-center gap-3">
        <View
          className="overflow-hidden rounded-xl bg-panel border-2 border-border"
          style={{ width: 54, height: 96 }}
          accessible
          accessibilityLabel="Camera preview"
          accessibilityRole="image"
        >
          {/* The camera view keeps the sensor's 9:16 portrait shape: expo-camera crops each
              picture to the camera view's own shape (1280x720 once arrived as 720x570). */}
          <CameraView
            ref={cameraRef}
            style={{ width: '100%', aspectRatio: 9 / 16 }}
            facing="back"
            active={focused || toTests}
            animateShutter={false} // no capture animation
            mute // pictures only: the camera never takes the microphone or the audio session
            pictureSize={settings.pictureSize || undefined}
            onCameraReady={() => {
              cameraReady.current = true
              setCameraReadyState(true)
              // Remember which picture sizes this camera really offers, for the Settings screen.
              void cameraRef.current
                ?.getAvailablePictureSizesAsync()
                .then(savePictureSizes)
                .catch(() => undefined)
            }}
            onMountError={(event) => report(`The camera could not start: ${event.message}`, 'bad', 'error')}
          />
        </View>
        <View
          className="flex-1 flex-row items-center gap-2"
          accessible
          accessibilityLabel={camera.message}
          accessibilityLiveRegion="polite"
        >
          <Ionicons name={TONE_ICON[camera.tone]} size={28} color={TONE_COLOR[camera.tone]} />
          <Text className="flex-1 text-body font-bold" style={{ color: TONE_COLOR[camera.tone] }} numberOfLines={3}>
            {camera.message}
          </Text>
        </View>
        <BigButton
          label={running ? 'Stop' : 'Start'}
          hint={running ? 'Stops the camera and sending pictures' : 'Starts the camera and sending pictures'}
          color={colors.panel}
          height={sizes.target}
          style={{ minWidth: 96 }}
          onPress={running ? stop : start}
        />
      </View>

      <AskArea
        ref={askRef}
        getUrls={getUrls}
        getSessionId={getSessionId}
        settings={settings}
        blocker={blocker}
        onPhase={onPhase}
        onResult={onResult}
        onQuestionStart={stopWarning}
      />

      <View className="flex-row gap-3">
        <BigButton
          label="Settings"
          hint="Server, asking and camera settings. The camera pauses while it is open."
          onPress={openSettings}
          style={{ flex: 1 }}
        />
        <BigButton
          label="Tests"
          hint="Live numbers, microphone level, sound and speech tests"
          onPress={openTests}
          style={{ flex: 1 }}
        />
      </View>
    </SafeAreaView>
  )
}
