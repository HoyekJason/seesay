// Settings: where the server is (LAN IP, hotspot IP or tunnel URL), the access token, and the
// picture size / quality used for the stream. "Test connection" checks HTTP, the token and a
// WebSocket, and says which scheme (http/ws or https/wss) was used.
import { useFocusEffect, useRouter } from 'expo-router'
import { useCallback, useState } from 'react'
import { ScrollView, StyleSheet, Switch, Text, TextInput, View } from 'react-native'
import { SafeAreaView } from 'react-native-safe-area-context'
import { BigButton } from '../components/BigButton'
import { announce, cue } from '../lib/cues'
import { authHeaders, parseServerAddress } from '../lib/server'
import {
  DEFAULT_SETTINGS,
  loadPictureSizes,
  loadSettings,
  saveSettings,
  type QuestionLanguage,
  type Settings,
} from '../lib/settings'

const LANGUAGES: [QuestionLanguage, string][] = [
  ['auto', 'Detect'],
  ['en', 'English'],
  ['fr', 'Français'],
]
import { colors, sizes } from '../lib/theme'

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

  useFocusEffect(
    useCallback(() => {
      void loadSettings().then(setSettings)
      void loadPictureSizes().then(setCameraSizes)
    }, []),
  )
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
    <SafeAreaView style={styles.screen} edges={['bottom', 'left', 'right']}>
      <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
        <Text style={styles.label} nativeID="server-label">
          Server address
        </Text>
        <TextInput
          style={styles.input}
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
        <Text style={styles.help}>
          An IP address with port 8000, or a full address starting with https. Without http or https in front, plain
          http is used.
        </Text>

        <Text style={styles.label}>Access token</Text>
        <TextInput
          style={styles.input}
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
          <Text style={styles.result} accessibilityLiveRegion="polite">
            {result}
          </Text>
        )}

        <Text style={styles.label} accessibilityRole="header">
          Picture size
        </Text>
        <Text style={styles.help}>
          {cameraSizes.length > 0
            ? 'These are the sizes this camera reports.'
            : 'The camera has not reported its sizes yet; these are common names and may be ignored.'}
        </Text>
        <View style={styles.options}>
          {pictureSizes.map((size) => (
            <BigButton
              key={size}
              label={/^\d+x\d+$/.test(size) ? size.replace('x', ' × ') : size}
              selected={settings.pictureSize === size}
              color={colors.panel}
              style={styles.option}
              onPress={() => update({ pictureSize: size })}
            />
          ))}
          <BigButton
            label="Camera default"
            selected={settings.pictureSize === ''}
            color={colors.panel}
            style={styles.option}
            onPress={() => update({ pictureSize: '' })}
          />
        </View>

        <Text style={styles.label} accessibilityRole="header">
          Picture quality
        </Text>
        <View style={styles.options}>
          {QUALITIES.map((quality) => (
            <BigButton
              key={quality}
              label={`${Math.round(quality * 100)} percent`}
              selected={settings.quality === quality}
              color={colors.panel}
              style={styles.option}
              onPress={() => update({ quality })}
            />
          ))}
        </View>

        <Text style={styles.label} accessibilityRole="header">
          Question language
        </Text>
        <View style={styles.options}>
          {LANGUAGES.map(([value, label]) => (
            <BigButton
              key={value}
              label={label}
              hint={value === 'auto' ? 'The server recognises English or French' : undefined}
              selected={settings.questionLanguage === value}
              color={colors.panel}
              style={styles.option}
              onPress={() => update({ questionLanguage: value })}
            />
          ))}
        </View>

        <View style={styles.switchRow}>
          <Text style={[styles.label, styles.switchLabel]}>Fast capture (skip processing)</Text>
          <Switch
            value={settings.skipProcessing}
            onValueChange={(skipProcessing) => update({ skipProcessing })}
            accessibilityLabel="Fast capture, skip processing"
            accessibilityHint="Faster pictures; the server turns them the right way up"
          />
        </View>

        <BigButton label="Save" color={colors.start} height={96} onPress={() => void save()} />
      </ScrollView>
    </SafeAreaView>
  )
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.background },
  content: { padding: 16, gap: 12 },
  label: { color: colors.text, fontSize: sizes.text, fontWeight: '700', marginTop: 8 },
  help: { color: colors.muted, fontSize: 15 },
  input: {
    minHeight: sizes.target,
    borderRadius: sizes.radius,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.panel,
    color: colors.text,
    fontSize: sizes.text,
    paddingHorizontal: 16,
  },
  result: { color: colors.warn, fontSize: 17 },
  options: { flexDirection: 'row', flexWrap: 'wrap', gap: 10 },
  option: { flexGrow: 1, flexBasis: '45%', borderWidth: 1, borderColor: colors.border },
  switchRow: { flexDirection: 'row', alignItems: 'center', minHeight: sizes.target, gap: 12 },
  switchLabel: { flex: 1, marginTop: 0 },
})
