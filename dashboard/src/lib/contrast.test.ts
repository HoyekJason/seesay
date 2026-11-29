/// <reference types="node" />
// Reads index.css from disk (Vitest does not load CSS contents through imports).
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { contrastRatio, themeColors } from './contrast.ts'

const css = readFileSync(new URL('../index.css', import.meta.url), 'utf8')

// [text, background] pairs the dashboard uses for text. AA: 4.5:1.
const PAIRS: [string, string][] = [
  ['foreground', 'background'],
  ['foreground', 'card'],
  ['muted-foreground', 'background'],
  ['muted-foreground', 'card'],
  ['muted-foreground', 'muted'],
  ['primary-foreground', 'primary'],
  ['primary', 'card'],
  ['secondary-foreground', 'secondary'],
  ['ok', 'card'],
  ['warn', 'card'],
  ['bad', 'card'],
  ['bad', 'background'],
  ['sos-foreground', 'sos'],
]

describe('theme contrast (WCAG AA 4.5:1)', () => {
  it('matches the WCAG formula', () => {
    expect(contrastRatio('#000000', '#ffffff')).toBeCloseTo(21, 5)
  })

  for (const [theme, selector] of [
    ['light', ':root'],
    ['dark', '.dark'],
  ] as const) {
    it(`${theme} theme: every text colour on its background`, () => {
      const colors = { ...themeColors(css, ':root'), ...themeColors(css, selector) }
      const failing = PAIRS.filter(([fg, bg]) => {
        const a = colors[fg]
        const b = colors[bg]
        return !a || !b || contrastRatio(a, b) < 4.5
      }).map(([fg, bg]) => `${fg} on ${bg}`)
      expect(failing).toEqual([])
    })
  }
})
