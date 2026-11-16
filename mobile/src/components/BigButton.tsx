// One button style for the whole app: large target, high contrast, always labelled for
// VoiceOver. `label` is what is shown AND what is read; `hint` adds what will happen.
import { Pressable, StyleSheet, Text, type ViewStyle } from 'react-native'
import { colors, sizes } from '../lib/theme'

interface Props {
  label: string
  hint?: string
  onPress: () => void
  color?: string
  height?: number
  disabled?: boolean
  selected?: boolean
  style?: ViewStyle
}

export function BigButton({ label, hint, onPress, color = colors.accent, height = sizes.target, disabled, selected, style }: Props) {
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityHint={hint}
      accessibilityState={{ disabled: disabled === true, selected: selected === true }}
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [
        styles.button,
        { backgroundColor: color, minHeight: height, opacity: disabled ? 0.45 : pressed ? 0.75 : 1 },
        selected ? styles.selected : null,
        style,
      ]}
    >
      <Text style={[styles.label, height >= sizes.mainButton ? styles.mainLabel : null]}>{label}</Text>
    </Pressable>
  )
}

const styles = StyleSheet.create({
  button: {
    borderRadius: sizes.radius,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 16,
    paddingVertical: 10,
  },
  selected: { borderWidth: 4, borderColor: colors.text },
  label: { color: colors.text, fontSize: sizes.text, fontWeight: '700', textAlign: 'center' },
  mainLabel: { fontSize: 44 },
})
