// Settings, in three groups with VoiceOver headings (the rotor can jump between them):
//   Server — address (LAN IP, hotspot IP or tunnel URL), access token, Test connection (checks
//            HTTP, the token and a WebSocket, and says which scheme was used);
//   Asking — question language, the silence that ends a question, microphone level, longest
//            question;
//   Voice  — speak answers on or off, speech rate, volume (0.9.0; also changeable from the
//            dashboard);
//   Camera — picture size, quality, fast capture;
//   Warnings — obstacle warnings on or off (0.11.0; also changeable from the dashboard);
//   Emergency — the keeper's name and number, offered as a call after an SOS (0.9.2; kept on
//            the phone only, never reported to the server or the dashboard);
//   Keeper exception — the server's switch for the enrolled keeper's unblurred face (0.10.0;
//            applied at once, enrolment is on the dashboard).
import { useFocusEffect, useRouter } from 'expo-router'
import { useCallback, useState, type ReactNode } from 'react'
import { ScrollView, Switch, Text, TextInput, View } from 'react-native'
import { SafeAreaView } from 'react-native-safe-area-context'
import { BigButton } from '../components/BigButton'
import { announce, cue } from '../lib/cues'
import {
  faceKeeperSummary,
  fetchFaceKeeper,
  setFaceKeeperException,
  type FaceKeeperState,
} from '../lib/faceKeeper'
import { authHeaders, parseServerAddress } from '../lib/server'
import {
  DEFAULT_SETTINGS,
  loadPictureSizes,
  loadSettings,
  MAX_QUESTION_CHOICES_MS,
  MIC_LEVELS,
  saveSettings,
  SILENCE_CHOICES_MS,
  SPEECH_RATE_CHOICES,
  SPEECH_VOLUME_CHOICES,
  type QuestionLanguage,
  type Settings,
} from '../lib/settings'
import type { MicLevel } from '../lib/silence'
import { colors } from '../lib/theme'

const LANGUAGES: [QuestionLanguage, string][] = [
  ['auto', 'Detect'],
  ['en', 'English'],
  ['fr', 'Français'],
  ['ar', 'العربية'],
]
const MIC_LABELS: Record<MicLevel, [string, string]> = {
  quiet: ['Quiet place', 'Soft speech counts. For a quiet room.'],
  normal: ['Normal', 'For most places.'],
  noisy: ['Noisy place', 'Only clear, loud speech counts. For the street.'],
}
const seconds = (ms: number) => `${ms / 1000} s`
const RATE_LABELS: Record<number, string> = { 0.75: 'Slow', 1: 'Normal', 1.25: 'Fast', 1.5: 'Faster' }

// Used only until the camera has reported its own sizes (after the main screen opened once).
const FALLBACK_SIZES = ['640x480', '1280x720', '1920x1080', '3840x2160']
const QUALITIES = [0.3, 0.5, 0.7, 0.9]
const TEST_TIMEOUT_MS = 8000

async function testConnection(settings: Settings): Promise<string> {
  const urls = parseServerAddress(settings.serverAddress)
  if (!urls) return 'That is not a usable address. Example: 192.168.40.101:8000 or https://name.example.com'
  const headers = { Accept: 'application/json', ...authHeaders(settings.token) }
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), TEST_TIMEOUT_MS)
  let version = ''
  try {
    const check = await fetch(`${urls.http}/api/auth/check`, { headers, signal: controller.signal })
    if (!check.ok) return `The server answered ${check.status} on ${urls.http}.`
    const auth = (await check.json()) as { required?: boolean; authorized?: boolean }
    if (auth.required && !auth.authorized) {
      return settings.token ? 'Reached the server, but the access token was not accepted.' : 'Reached the server. It needs an access token.'
    }
    const status = await fetch(`${urls.http}/api/system/status`, { headers, signal: controller.signal })
    if (status.ok) version = String(((await status.json()) as { version?: unknown }).version ?? '')
  } catch (err) {
    const reason = err instanceof Error ? (err.name === 'AbortError' ? 'no answer (timeout)' : err.message) : String(err)
    return `Could not reach ${urls.http}: ${reason}`
  } finally {
    clearTimeout(timer)
  }

  const socketResult = await new Promise<string>((resolve) => {
    const NativeWebSocket = WebSocket as unknown as new (
      url: string,
      protocols?: string[] | null,
      options?: { headers: Record<string, string> },
    ) => WebSocket
    const socket = new NativeWebSocket(`${urls.ws}/ws/events`, null, { headers: authHeaders(settings.token) })
    const done = (text: string) => {
      clearTimeout(limit)
      socket.onopen = socket.onmessage = socket.onerror = socket.onclose = null
      try {
        socket.close()
      } catch {
        // already closed
      }
      resolve(text)
    }
    const limit = setTimeout(() => done('WebSocket: no answer (timeout).'), TEST_TIMEOUT_MS)
    socket.onmessage = () => done('WebSocket works.')
    socket.onerror = () => done('WebSocket failed to connect.')
    socket.onclose = (event: CloseEvent) => done(`WebSocket closed (code ${event.code}).`)
  })
  return `Connected to ${urls.http}${version ? ` (backend ${version})` : ''}. ${socketResult} Scheme: ${urls.ws.split(':')[0]}.`
}

export default function SettingsScreen() {
  const router = useRouter()
  const [settings, setSettings] = useState<Settings>(DEFAULT_SETTINGS)
  const [result, setResult] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [cameraSizes, setCameraSizes] = useState<string[]>([])
  const [faceKeeper, setFaceKeeper] = useState<FaceKeeperState | null>(null)
  const [faceKeeperBusy, setFaceKeeperBusy] = useState(false)

  useFocusEffect(
    useCallback(() => {
      void loadSettings().then((loaded) => {
        setSettings(loaded)
        const urls = parseServerAddress(loaded.serverAddress)
        if (urls) {
          fetchFaceKeeper(urls, loaded.token)
            .then(setFaceKeeper)
            .catch(() => setFaceKeeper(null))
        }
      })
      void loadPictureSizes().then(setCameraSizes)
    }, []),
  )

  // A server setting: applied at once (not with Save), and announced.
  const switchFaceKeeper = async (enabled: boolean) => {
    const urls = parseServerAddress(settings.serverAddress)
    if (!urls) return
    setFaceKeeperBusy(true)
    try {
      const state = await setFaceKeeperException(urls, settings.token, enabled)
      setFaceKeeper(state)
      announce(faceKeeperSummary(state))
    } catch (err) {
      cue('error')
      announce(err instanceof Error ? err.message : String(err))
    } finally {
      setFaceKeeperBusy(false)
    }
  }
  const pictureSizes = cameraSizes.length > 0 ? cameraSizes : FALLBACK_SIZES

  const update = (patch: Partial<Settings>) => setSettings((current) => ({ ...current, ...patch }))

  const save = async () => {
    await saveSettings(settings)
    announce('Settings saved.')
    cue('start')
    router.back()
  }

  const test = async () => {
    setBusy(true)
    setResult('Testing…')
    await saveSettings(settings)
    const text = await testConnection(settings)
    setResult(text)
    announce(text)
    cue(text.startsWith('Connected') && text.includes('WebSocket works') ? 'start' : 'error')
    setBusy(false)
  }

  return (
    <SafeAreaView style={{ flex: 1, backgroundColor: colors.background }} edges={['bottom', 'left', 'right']}>
      <ScrollView contentContainerClassName="p-4 gap-4" keyboardShouldPersistTaps="handled">
        <Group title="Server">
          <Label>Server address</Label>
          <TextInput
            className="min-h-target rounded-card border-2 border-border bg-panel text-text text-body px-4"
            value={settings.serverAddress}
            onChangeText={(serverAddress) => update({ serverAddress })}
            placeholder="192.168.40.101:8000"
            placeholderTextColor={colors.muted}
            autoCapitalize="none"
            autoCorrect={false}
            keyboardType="url"
            accessibilityLabel="Server address"
            accessibilityHint="Network address, hotspot address or tunnel address of the server"
          />
          <Help>
            An IP address with port 8000, or a full address starting with https. Without http or https in front, plain
            http is used.
          </Help>

          <Label>Access token</Label>
          <TextInput
            className="min-h-target rounded-card border-2 border-border bg-panel text-text text-body px-4"
            value={settings.token}
            onChangeText={(token) => update({ token })}
            placeholder="Leave empty if the server has none"
            placeholderTextColor={colors.muted}
            autoCapitalize="none"
            autoCorrect={false}
            secureTextEntry
            accessibilityLabel="Access token"
            accessibilityHint="The shared token from the server's configuration, if it has one"
          />

          <BigButton label={busy ? 'Testing…' : 'Test connection'} onPress={() => void test()} disabled={busy} />
          {result && (
            <Text className="text-body text-warn" accessibilityLiveRegion="polite">
              {result}
            </Text>
          )}
        </Group>

        <Group title="Asking">
          <Label>Question language</Label>
          <Options>
            {LANGUAGES.map(([value, label]) => (
              <Option
                key={value}
                label={label}
                hint={value === 'auto' ? 'The server recognises English, French or Arabic' : undefined}
                selected={settings.questionLanguage === value}
                onPress={() => update({ questionLanguage: value })}
              />
            ))}
          </Options>

          <Label>Arabic style</Label>
          <Help>For Arabic answers and messages: Modern Standard Arabic, or the Lebanese dialect.</Help>
          <Options>
            <Option
              label="Standard (فصحى)"
              selected={settings.arabicStyle === 'standard'}
              onPress={() => update({ arabicStyle: 'standard' })}
            />
            <Option
              label="Lebanese (لبناني)"
              selected={settings.arabicStyle === 'lebanese'}
              onPress={() => update({ arabicStyle: 'lebanese' })}
            />
          </Options>

          <Label>Stop listening after a silence of</Label>
          <Help>Once you stop speaking, the question is sent after this much silence.</Help>
          <Options>
            {SILENCE_CHOICES_MS.map((ms) => (
              <Option key={ms} label={seconds(ms)} selected={settings.silenceMs === ms} onPress={() => update({ silenceMs: ms })} />
            ))}
          </Options>

          <Label>Microphone level</Label>
          <Help>How loud speech must be to count. The Tests screen shows what the microphone hears.</Help>
          <Options>
            {MIC_LEVELS.map((level) => (
              <Option
                key={level}
                label={MIC_LABELS[level][0]}
                hint={MIC_LABELS[level][1]}
                selected={settings.micLevel === level}
                onPress={() => update({ micLevel: level })}
              />
            ))}
          </Options>

          <Label>Longest question</Label>
          <Options>
            {MAX_QUESTION_CHOICES_MS.map((ms) => (
              <Option
                key={ms}
                label={seconds(ms)}
                selected={settings.maxQuestionMs === ms}
                onPress={() => update({ maxQuestionMs: ms })}
              />
            ))}
          </Options>
        </Group>

        <Group title="Voice">
          <View className="flex-row items-center min-h-target gap-3">
            <Text className="flex-1 text-lead font-bold text-text">Speak the answers</Text>
            <Switch
              value={settings.voiceEnabled}
              onValueChange={(voiceEnabled) => update({ voiceEnabled })}
              accessibilityLabel="Speak the answers"
              accessibilityHint="When off, VoiceOver reads the answers instead"
            />
          </View>

          <Label>Speech rate</Label>
          <Options>
            {SPEECH_RATE_CHOICES.map((rate) => (
              <Option
                key={rate}
                label={RATE_LABELS[rate] ?? `${rate}×`}
                selected={settings.speechRate === rate}
                onPress={() => update({ speechRate: rate })}
              />
            ))}
          </Options>

          <Label>Volume</Label>
          <Options>
            {SPEECH_VOLUME_CHOICES.map((volume) => (
              <Option
                key={volume}
                label={`${Math.round(volume * 100)} percent`}
                selected={settings.speechVolume === volume}
                onPress={() => update({ speechVolume: volume })}
              />
            ))}
          </Options>
        </Group>

        <Group title="Camera">
          <Label>Picture size</Label>
          <Help>
            {cameraSizes.length > 0
              ? 'These are the sizes this camera reports.'
              : 'The camera has not reported its sizes yet; these are common names and may be ignored.'}
          </Help>
          <Options>
            {pictureSizes.map((size) => (
              <Option
                key={size}
                label={/^\d+x\d+$/.test(size) ? size.replace('x', ' × ') : size}
                selected={settings.pictureSize === size}
                onPress={() => update({ pictureSize: size })}
              />
            ))}
            <Option label="Camera default" selected={settings.pictureSize === ''} onPress={() => update({ pictureSize: '' })} />
          </Options>

          <Label>Picture quality</Label>
          <Options>
            {QUALITIES.map((quality) => (
              <Option
                key={quality}
                label={`${Math.round(quality * 100)} percent`}
                selected={settings.quality === quality}
                onPress={() => update({ quality })}
              />
            ))}
          </Options>

          <View className="flex-row items-center min-h-target gap-3">
            <Text className="flex-1 text-lead font-bold text-text">Fast capture (skip processing)</Text>
            <Switch
              value={settings.skipProcessing}
              onValueChange={(skipProcessing) => update({ skipProcessing })}
              accessibilityLabel="Fast capture, skip processing"
              accessibilityHint="Faster pictures; the server turns them the right way up"
            />
          </View>
        </Group>

        <Group title="Warnings">
          <Help>
            A short sound and phrase when something is close in front of you or coming closer (a person, car, bike,
            bus, chair, dog…). Never while you ask or hear an answer. It is a helper, not a replacement for a cane or
            a guide dog.
          </Help>
          <View className="flex-row items-center min-h-target gap-3">
            <Text className="flex-1 text-lead font-bold text-text">Obstacle warnings</Text>
            <Switch
              value={settings.obstacleWarnings}
              onValueChange={(obstacleWarnings) => update({ obstacleWarnings })}
              accessibilityLabel="Obstacle warnings"
              accessibilityHint="Says when something is close in front of you or coming closer"
            />
          </View>
        </Group>

        <Group title="Emergency">
          <Help>
            Long-press the Ask area for 1 second: the app counts down 3, 2, 1 (a tap cancels), alerts the dashboard,
            then offers to call this person.
          </Help>
          <Label>Contact name</Label>
          <TextInput
            className="min-h-target rounded-card border-2 border-border bg-panel text-text text-body px-4"
            value={settings.keeperName}
            onChangeText={(keeperName) => update({ keeperName })}
            placeholder="For example Maya"
            placeholderTextColor={colors.muted}
            maxLength={40}
            accessibilityLabel="Emergency contact name"
          />
          <Label>Contact number</Label>
          <TextInput
            className="min-h-target rounded-card border-2 border-border bg-panel text-text text-body px-4"
            value={settings.keeperPhone}
            onChangeText={(keeperPhone) => update({ keeperPhone })}
            placeholder="+961 70 123 456"
            placeholderTextColor={colors.muted}
            keyboardType="phone-pad"
            maxLength={24}
            accessibilityLabel="Emergency contact phone number"
            accessibilityHint="Offered as a call after an SOS. Kept on this phone only."
          />
        </Group>

        <Group title="Keeper exception">
          <Help>
            {faceKeeperSummary(faceKeeper)} This is a server setting: it changes at once. Enrol or delete the keeper on
            the dashboard.
          </Help>
          <View className="flex-row items-center min-h-target gap-3">
            <Text className="flex-1 text-lead font-bold text-text">Keeper exception</Text>
            <Switch
              value={faceKeeper?.exception_enabled === true}
              disabled={faceKeeperBusy || !faceKeeper?.enrolled || !faceKeeper.available}
              onValueChange={(enabled) => void switchFaceKeeper(enabled)}
              accessibilityLabel="Keeper exception"
              accessibilityHint="When on, the enrolled keeper's face stays unblurred and answers may say their name"
            />
          </View>
        </Group>

        <BigButton label="Save" color={colors.ready} textColor={colors.onState} height={96} onPress={() => void save()} />

        <Group title="About">
          <Help>
            SeeSay — Describe the World, a course project. Answers come from what the camera saw; it is a helper,
            not a replacement for a cane or a guide dog. Voice by ElevenLabs (when the server has an ElevenLabs
            key; otherwise the phone's own voice).
          </Help>
        </Group>
      </ScrollView>
    </SafeAreaView>
  )
}

/** A titled group; the title is a VoiceOver heading. */
function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <View className="gap-3 rounded-card border-2 border-border p-4">
      <Text className="text-title font-extrabold text-text" accessibilityRole="header">
        {title}
      </Text>
      {children}
    </View>
  )
}

function Label({ children }: { children: ReactNode }) {
  return <Text className="text-lead font-bold text-text mt-2">{children}</Text>
}

function Help({ children }: { children: ReactNode }) {
  return <Text className="text-body text-muted">{children}</Text>
}

function Options({ children }: { children: ReactNode }) {
  return <View className="flex-row flex-wrap gap-2.5">{children}</View>
}

function Option(props: { label: string; hint?: string; selected: boolean; onPress: () => void }) {
  return <BigButton {...props} style={{ flexGrow: 1, flexBasis: '45%' }} />
}
