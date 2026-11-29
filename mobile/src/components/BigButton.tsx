// One button style for the whole app: large target, high contrast, always labelled for
// VoiceOver. `label` is what is shown AND what is read; `hint` adds what will happen.
// Styled with NativeWind classes; the background colour stays a prop (raw value from the theme).
// The style is a plain object, never a function of `pressed`: NativeWind drops a function
// style on a component that also has a className (0.8.0 on the iPhone: no colour, no height).
import { useState } from 'react'
import { Pressable, Text, type ViewStyle } from 'react-native'
import { colors, sizes } from '../lib/theme'

interface Props {
  label: string
  hint?: string
  onPress: () => void
  color?: string
  /** Text colour; black on the bright state colours, white on dark panels. */
  textColor?: string
  height?: number
  disabled?: boolean
  selected?: boolean
  style?: ViewStyle
}

export function BigButton({
  label,
  hint,
  onPress,
  color = colors.panel,
  textColor = colors.text,
  height = sizes.target,
  disabled,
  selected,
  style,
}: Props) {
  const [pressed, setPressed] = useState(false)
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityHint={hint}
      accessibilityState={{ disabled: disabled === true, selected: selected === true }}
      disabled={disabled}
      onPress={onPress}
      onPressIn={() => setPressed(true)}
      onPressOut={() => setPressed(false)}
      className={`items-center justify-center rounded-card px-4 py-2.5 border-2 ${selected ? 'border-text' : 'border-border'}`}
      style={[
        { backgroundColor: color, minHeight: height, opacity: disabled ? 0.45 : pressed ? 0.75 : 1 },
        selected ? { borderWidth: 4 } : null,
        style,
      ]}
    >
      <Text className="text-center font-bold text-body" style={{ color: textColor }}>
        {selected ? `✓ ${label}` : label}
      </Text>
    </Pressable>
  )
}
