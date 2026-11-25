// High-contrast colours and large sizes: the app must stay usable with low vision and with
// VoiceOver. Every state colour carries black text at a contrast of at least 7:1 (WCAG AAA),
// checked by a test. The colours live in palette.json, shared with tailwind.config.js.
import palette from './palette.json'

export const colors = palette

export const sizes = {
  target: 64,
  mainButton: 160,
  streamButton: 64,
  text: 20,
  title: 28,
  radius: 16,
}
