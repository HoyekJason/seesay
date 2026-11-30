// Obstacle warnings (0.11.0): when the phone says a warning, and in which language.
import { isObstacleWarning, warningToSay, type ObstacleWarning } from './obstacles'
import { parseServerMessage } from './protocol'
import { applyChanges, reportOf } from './remoteSettings'
import { DEFAULT_SETTINGS, sanitize } from './settings'

const warning: ObstacleWarning = {
  type: 'obstacle.warning',
  label: 'car',
  reason: 'close',
  phrases: { en: 'Car ahead.', fr: 'Une voiture devant vous.', ar: 'سيارة أمامك.' },
}

describe('warningToSay', () => {
  it('says the phrase in the app language', () => {
    expect(warningToSay(warning, { enabled: true, busy: false, language: 'fr' })).toBe('Une voiture devant vous.')
    expect(warningToSay(warning, { enabled: true, busy: false, language: 'ar' })).toBe('سيارة أمامك.')
    expect(warningToSay(warning, { enabled: true, busy: false, language: 'de' })).toBe('Car ahead.')
  })

  it('never says it during a question or an answer, or when switched off', () => {
    expect(warningToSay(warning, { enabled: true, busy: true, language: 'en' })).toBeNull()
    expect(warningToSay(warning, { enabled: false, busy: false, language: 'en' })).toBeNull()
  })
})

describe('the warning message', () => {
  it('is recognised on the stream socket, and junk is not', () => {
    expect(parseServerMessage(JSON.stringify(warning))).toEqual(warning)
    expect(isObstacleWarning({ type: 'obstacle.warning', label: 'car' })).toBe(false)
    expect(parseServerMessage(JSON.stringify({ type: 'obstacle.warning', reason: 'close' }))).toBeNull()
  })
})

describe('the Obstacle warnings setting', () => {
  it('is on by default, kept when saved, and reported to the dashboard', () => {
    expect(DEFAULT_SETTINGS.obstacleWarnings).toBe(true)
    expect(sanitize({ obstacleWarnings: false }).obstacleWarnings).toBe(false)
    expect(sanitize({}).obstacleWarnings).toBe(true)
    expect(reportOf(DEFAULT_SETTINGS)).toHaveProperty('obstacleWarnings', true)
  })

  it('can be switched from the dashboard', () => {
    const result = applyChanges(DEFAULT_SETTINGS, { obstacleWarnings: false })
    expect(result.ok && result.settings.obstacleWarnings).toBe(false)
  })
})
