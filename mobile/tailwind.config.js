// Tailwind for NativeWind. The colours come from src/lib/palette.json, the same file
// lib/theme.ts reads, so className colours and raw style colours never drift apart.
const palette = require('./src/lib/palette.json')

/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ['./src/**/*.{ts,tsx}'],
  presets: [require('nativewind/preset')],
  theme: {
    extend: {
      colors: palette,
      // Nothing smaller than 20 pt on the main screen; the scale follows iOS Dynamic Type.
      fontSize: { body: 20, lead: 24, title: 28, state: 48 },
      minHeight: { target: 64 },
      borderRadius: { card: 16 },
    },
  },
}
