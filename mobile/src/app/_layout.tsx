// Root layout (Expo Router): three screens in a stack, dark theme. The header titles are what
// VoiceOver reads when a screen opens. global.css loads NativeWind (Tailwind classes).
import '../../global.css'
import { Stack } from 'expo-router'
import { StatusBar } from 'expo-status-bar'
import { useEffect } from 'react'
import { prepareCues, releaseCues } from '../lib/cues'
import { colors } from '../lib/theme'

export default function RootLayout() {
  useEffect(() => {
    void prepareCues()
    return releaseCues
  }, [])

  return (
    <>
      <StatusBar style="light" />
      <Stack
        screenOptions={{
          headerStyle: { backgroundColor: colors.background },
          headerTintColor: colors.text,
          headerTitleStyle: { fontSize: 24, fontWeight: '800' },
          contentStyle: { backgroundColor: colors.background },
        }}
      >
        <Stack.Screen name="index" options={{ title: 'Describe the World' }} />
        <Stack.Screen name="settings" options={{ title: 'Settings' }} />
        <Stack.Screen name="tests" options={{ title: 'Tests and numbers' }} />
      </Stack>
    </>
  )
}
