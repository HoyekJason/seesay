// Arabic (0.12.0): spoken and announced messages in Arabic; screen labels stay English.
jest.mock('expo-secure-store', () => ({ getItemAsync: jest.fn(), setItemAsync: jest.fn() }))
jest.mock('expo-audio', () => ({ AudioQuality: { MEDIUM: 64 }, IOSOutputFormat: { MPEG4AAC: 'aac ' } }))
jest.mock('expo-file-system', () => ({ File: class {} }))
import { applyChanges } from './remoteSettings'
import { DEFAULT_SETTINGS, sanitize } from './settings'
import { sosMessage } from './sos'
import { talkHint, talkLabel, talkLook, textDirection } from './talk'
import { warningToSay, type ObstacleWarning } from './obstacles'
import { appLanguage, message, speechLanguage, wording, type MessageKey } from './voice'

const KEYS: MessageKey[] = [
  'listening',
  'nothingHeard',
  'stillThinking',
  'stopped',
  'sending',
  'failed',
  'noServer',
  'noMic',
  'thinking',
]

describe('Arabic as the app language', () => {
  it('is a question language that is kept and can be set from the dashboard', () => {
    expect(sanitize({ questionLanguage: 'ar' }).questionLanguage).toBe('ar')
    const result = applyChanges(DEFAULT_SETTINGS, { questionLanguage: 'ar' })
    expect(result.ok && result.settings.questionLanguage).toBe('ar')
  })

  it('speaks with the Arabic voice and has every message in Arabic', () => {
    expect(appLanguage('ar')).toBe('ar')
    expect(speechLanguage('ar')).toBe('ar-SA')
    for (const key of KEYS) {
      expect(textDirection(message(key, 'ar'))).toBe('rtl')
      expect(message(key, 'ar')).not.toBe(message(key, 'en'))
    }
  })

  it('reads the Ask area in Arabic but keeps the words on screen in English', () => {
    expect(talkLook('ready', 'ar').word).toBe('Ready')
    expect(talkLabel({ phase: 'ready', detail: null }, 'ar')).toBe('جاهز. المس لطرح سؤال')
    expect(talkHint('speaking', 'ar')).toBe('يوقف الجواب')
    expect(talkHint('speaking', 'en')).toBe('Stops the answer')
  })

  it('says the SOS result in Arabic', () => {
    expect(sosMessage({ sent: true, at: 'x' }, 'مايا', true, 'ar')).toBe('أُرسل تنبيه الطوارئ. المس زر الاتصال للاتصال بـ مايا.')
    expect(sosMessage({ sent: false, reason: 'x' }, '', false, 'ar')).toBe('تعذّر إرسال تنبيه الطوارئ. لا يوجد رقم طوارئ في الإعدادات.')
  })
})

describe('textDirection', () => {
  it('is right-to-left for Arabic text and left-to-right otherwise', () => {
    expect(textDirection('النص المكتوب هو "EXIT".')).toBe('rtl')
    expect(textDirection('The text reads "مخرج".')).toBe('ltr')
    expect(textDirection('')).toBe('ltr')
  })
})

describe('Arabic style: Lebanese (0.13.2)', () => {
  it('is a setting, standard by default, kept and changeable from the dashboard', () => {
    expect(DEFAULT_SETTINGS.arabicStyle).toBe('standard')
    expect(sanitize({ arabicStyle: 'lebanese' }).arabicStyle).toBe('lebanese')
    expect(sanitize({ arabicStyle: 'egyptian' }).arabicStyle).toBe('standard')
    const result = applyChanges(DEFAULT_SETTINGS, { arabicStyle: 'lebanese' })
    expect(result.ok && result.settings.arabicStyle).toBe('lebanese')
  })

  it('gives Lebanese messages only for Arabic', () => {
    expect(wording('ar', 'lebanese')).toBe('ar-lb')
    expect(wording('ar', 'standard')).toBe('ar')
    expect(wording('fr', 'lebanese')).toBe('fr')
    for (const key of KEYS) {
      expect(message(key, 'ar-lb')).not.toBe(message(key, 'ar'))
      expect(textDirection(message(key, 'ar-lb'))).toBe('rtl')
    }
    expect(talkLabel({ phase: 'ready', detail: null }, 'ar-lb')).toBe('جاهز. كبس لتسأل سؤال')
    expect(talkHint('speaking', 'ar-lb')).toBe('بيوقّف الجواب')
    expect(sosMessage({ sent: true, at: 'x' }, 'مايا', true, 'ar-lb')).toBe(
      'انبعت تنبيه الطوارئ. كبس على زر الاتصال لتتصل بـ مايا.',
    )
  })

  it('says the Lebanese warning phrase, else the standard one', () => {
    const warning: ObstacleWarning = {
      type: 'obstacle.warning',
      label: 'car',
      reason: 'close',
      phrases: { en: 'Car ahead.', ar: 'سيارة أمامك.', 'ar-lb': 'سيارة قدامك.' },
    }
    expect(warningToSay(warning, { enabled: true, busy: false, language: 'ar-lb' })).toBe('سيارة قدامك.')
    const older = { ...warning, phrases: { en: 'Car ahead.', ar: 'سيارة أمامك.' } }
    expect(warningToSay(older, { enabled: true, busy: false, language: 'ar-lb' })).toBe('سيارة أمامك.')
  })
})
