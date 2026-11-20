// Main screen: the camera preview, a status line, the Start/Stop button and a large
// "Ask a question" button (hold to talk; tap to start / tap to send with VoiceOver).
//
// Start = create a session and send still pictures to the server over a WebSocket (Expo Go
// cannot load WebRTC). Stop = close the connection and let the screen sleep again.
// Every state change is announced (VoiceOver), with a sound and a haptic tap, so the screen
// does not have to be seen. The shutter sound and the capture animation are switched off.
import { CameraView, useCameraPermissions } from 'expo-camera'
import { activateKeepAwakeAsync, deactivateKeepAwake } from 'expo-keep-awake'
import { useFocusEffect, useRouter } from 'expo-router'
import { useCallback, useEffect, useRef, useState } from 'react'
import { ScrollView, StyleSheet, Text, View } from 'react-native'
import { SafeAreaView } from 'react-native-safe-area-context'
import { BigButton } from '../components/BigButton'
import { TalkButton } from '../components/TalkButton'
import { announce, cue } from '../lib/cues'
import { StillPublisher, type Picture, type PublisherState, type PublisherStats } from '../lib/publisher'
import { parseServerAddress } from '../lib/server'
import { DEFAULT_SETTINGS, loadSettings, savePictureSizes, type Settings } from '../lib/settings'
import { colors, sizes } from '../lib/theme'

const KEEP_AWAKE_TAG = 'streaming'

function describeState(state: PublisherState): { message: string; tone: 'ok' | 'wait' | 'bad' } {
  switch (state.kind) {
    case 'starting':
      return { message: `${state.message}.`, tone: 'wait' }
    case 'connecting':
      return { message: state.attempt > 0 ? 'Reconnecting.' : 'Connecting to the server.', tone: 'wait' }
    case 'live':
      return { message: 'Streaming. The camera is live.', tone: 'ok' }
    case 'reconnecting':
      return {
        message: `Connection lost. Trying again in ${Math.round(state.delayMs / 1000)} seconds.`,
        tone: 'bad',
      }
    case 'stopped':
      return state.reason
        ? { message: `Stopped. ${state.reason}`, tone: 'bad' }
        : { message: 'Stopped. Press Start to stream again.', tone: 'wait' }
  }
}

export default function MainScreen() {
  const router = useRouter()
  const [permission, requestPermission] = useCameraPermissions()
  const [settings, setSettings] = useState<Settings>(DEFAULT_SETTINGS)
  const [running, setRunning] = useState(false)
  const [status, setStatus] = useState<{ message: string; tone: 'ok' | 'wait' | 'bad' }>({
    message: 'Ready. Press Start.',
    tone: 'wait',
  })
  const [stats, setStats] = useState<PublisherStats | null>(null)
  const [minutes, setMinutes] = useState<string[]>([])
  const [lastQuestion, setLastQuestion] = useState<string | null>(null)
  const [focused, setFocused] = useState(true)

  const cameraRef = useRef<CameraView>(null)
  const cameraReady = useRef(false)
  const publisherRef = useRef<StillPublisher | null>(null)
  const settingsRef = useRef(settings)
  const lastKind = useRef<PublisherState['kind'] | null>(null)
  const minuteMark = useRef({ minute: 0, acked: 0 })

  // Reload the settings whenever this screen comes back into view (after the Settings screen).
  useFocusEffect(
    useCallback(() => {
      setFocused(true)
      void loadSettings().then((loaded) => {
        settingsRef.current = loaded
        setSettings(loaded)
      })
      return () => setFocused(false)
    }, []),
  )

  const say = useCallback((message: string, tone: 'ok' | 'wait' | 'bad') => {
    setStatus({ message, tone })
    announce(message)
  }, [])

  const takePicture = useCallback(async (): Promise<Picture> => {
    const camera = cameraRef.current
    if (!camera || !cameraReady.current) throw new Error('camera not ready')
    const { quality, skipProcessing } = settingsRef.current
    const picture = await camera.takePictureAsync({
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
      const { message, tone } = describeState(state)
      // Announce and cue once per change of state, not on every repeat.
      if (state.kind !== lastKind.current || state.kind === 'stopped') {
        say(message, tone)
        if (state.kind === 'live') cue('start')
        else if (state.kind === 'reconnecting') cue('error')
        else if (state.kind === 'stopped') cue(state.reason ? 'error' : 'stop')
      } else {
        setStatus({ message, tone })
      }
      lastKind.current = state.kind
      if (state.kind === 'stopped') {
        publisherRef.current = null
        setRunning(false)
        deactivateKeepAwake(KEEP_AWAKE_TAG)
      }
    },
    [say],
  )

  const onStats = useCallback((next: PublisherStats) => {
    setStats(next)
    // One line per finished minute: the rate in the first and in the last minute of a long run
    // shows whether the phone slows down.
    const minute = Math.floor(next.secondsRunning / 60)
    if (minute > minuteMark.current.minute) {
      const count = next.acked - minuteMark.current.acked
      const line = `Minute ${minute}: ${(count / 60).toFixed(2)} pictures per second, ${Math.round(next.meanBytes / 1024)} kB each`
      minuteMark.current = { minute, acked: next.acked }
      setMinutes((lines) => [...lines, line].slice(-12))
    }
  }, [])

  const start = useCallback(() => {
    const urls = parseServerAddress(settingsRef.current.serverAddress)
    if (!urls) {
      say('Set the server address in Settings first.', 'bad')
      cue('error')
      return
    }
    lastKind.current = null
    minuteMark.current = { minute: 0, acked: 0 }
    setMinutes([])
    setStats(null)
    setRunning(true)
    void activateKeepAwakeAsync(KEEP_AWAKE_TAG)
    const publisher = new StillPublisher({
      urls,
      token: settingsRef.current.token,
      takePicture,
      onState,
      onStats,
    })
    publisherRef.current = publisher
    void publisher.start()
  }, [onState, onStats, say, takePicture])

  const stop = useCallback(() => {
    publisherRef.current?.stop()
  }, [])

  const getUrls = useCallback(() => parseServerAddress(settingsRef.current.serverAddress), [])
  const getSessionId = useCallback(() => publisherRef.current?.currentSessionId ?? null, [])
  const showStatus = useCallback(
    (message: string, tone: 'ok' | 'wait' | 'bad') => setStatus({ message, tone }),
    [],
  )

  // Leaving the app or this screen's component stops the stream.
  useEffect(() => () => publisherRef.current?.stop(), [])

  if (!permission) return <View style={styles.screen} />

  if (!permission.granted) {
    return (
      <SafeAreaView style={styles.screen} edges={['bottom', 'left', 'right']}>
        <View style={styles.center}>
          <Text style={styles.status} accessibilityRole="header">
            The app needs the camera to describe what is in front of you.
          </Text>
          <BigButton
            label="Allow camera"
            hint="Opens the system question for camera access"
            height={sizes.mainButton}
            onPress={() => void requestPermission()}
          />
        </View>
      </SafeAreaView>
    )
  }

  const toneColor = status.tone === 'ok' ? colors.start : status.tone === 'bad' ? colors.warn : colors.text
  return (
    <SafeAreaView style={styles.screen} edges={['bottom', 'left', 'right']}>
      <View style={styles.preview} accessible accessibilityLabel="Camera preview" accessibilityRole="image">
        {/* The camera view keeps the sensor's 9:16 portrait shape and is clipped by this box:
            expo-camera crops each picture to the camera view's own shape, so a short, wide
            view would cut the picture down (1280x720 arrived as 720x570). */}
        <CameraView
          ref={cameraRef}
          style={styles.camera}
          facing="back"
          active={focused}
          animateShutter={false} // no capture animation
          mute // pictures only: the camera never takes the microphone or the audio session
          pictureSize={settings.pictureSize || undefined}
          onCameraReady={() => {
            cameraReady.current = true
            // Remember which picture sizes this camera really offers, for the Settings screen.
            void cameraRef.current
              ?.getAvailablePictureSizesAsync()
              .then(savePictureSizes)
              .catch(() => undefined)
          }}
          onMountError={(event) => say(`The camera could not start: ${event.message}`, 'bad')}
        />
      </View>

      <Text style={[styles.status, { color: toneColor }]} accessibilityLiveRegion="polite" accessibilityRole="text">
        {status.message}
      </Text>

      <BigButton
        label={running ? 'Stop' : 'Start'}
        hint={running ? 'Stops sending pictures to the server' : 'Starts sending pictures to the server'}
        color={running ? colors.stop : colors.start}
        height={sizes.streamButton}
        onPress={running ? stop : start}
      />

      <TalkButton
        getUrls={getUrls}
        token={settings.token}
        getSessionId={getSessionId}
        language={settings.questionLanguage}
        onStatus={showStatus}
        onResult={setLastQuestion}
      />

      <ScrollView style={styles.details} contentContainerStyle={styles.detailsContent}>
        {lastQuestion && <Text style={styles.detail}>{lastQuestion}</Text>}
        {stats && (
          <Text style={styles.detail} accessibilityLabel={statsSpoken(stats)}>
            {stats.fps.toFixed(1)} pictures per second · {Math.round(stats.meanBytes / 1024)} kB · {stats.width}×
            {stats.height} · {stats.acked} sent{'\n'}
            capture {stats.captureMs} ms · round trip {stats.roundTripMs} ms · skipped {stats.skippedBuffered} ·
            reconnects {stats.reconnects} · errors {stats.serverErrors} · buffer check{' '}
            {stats.bufferedAmountSupported ? 'available' : 'not available'}
          </Text>
        )}
        {minutes.map((line) => (
          <Text key={line} style={styles.detail}>
            {line}
          </Text>
        ))}
        <Text style={styles.detail}>
          Server: {settings.serverAddress || 'not set'} · picture {settings.pictureSize || 'default'} · quality{' '}
          {settings.quality}
        </Text>
      </ScrollView>

      <View style={styles.row}>
        <BigButton
          label="Settings"
          hint="Server address, access token and picture size"
          onPress={() => router.push('/settings')}
          disabled={running}
          style={styles.half}
          color={colors.panel}
        />
        <BigButton
          label="Tests"
          hint="Sound, haptic and speech tests"
          onPress={() => router.push('/tests')}
          disabled={running}
          style={styles.half}
          color={colors.panel}
        />
      </View>
    </SafeAreaView>
  )
}

function statsSpoken(stats: PublisherStats): string {
  return `${stats.fps.toFixed(1)} pictures per second, ${Math.round(stats.meanBytes / 1024)} kilobytes each, ${stats.acked} sent.`
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.background, padding: 12, gap: 12 },
  center: { flex: 1, justifyContent: 'center', gap: 24 },
  preview: {
    flex: 1,
    minHeight: 120,
    borderRadius: sizes.radius,
    overflow: 'hidden',
    backgroundColor: colors.panel,
    justifyContent: 'center',
  },
  camera: { width: '100%', aspectRatio: 9 / 16 },
  status: { color: colors.text, fontSize: sizes.title, fontWeight: '700', textAlign: 'center' },
  details: { maxHeight: 130 },
  detailsContent: { gap: 4 },
  detail: { color: colors.muted, fontSize: 15 },
  row: { flexDirection: 'row', gap: 12 },
  half: { flex: 1, borderWidth: 1, borderColor: colors.border },
})
