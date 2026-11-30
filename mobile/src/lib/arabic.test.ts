// Arabic (0.12.0): spoken and announced messages in Arabic; screen labels stay English.
jest.mock('expo-secure-store', () => ({ getItemAsync: jest.fn(), setItemAsync: jest.fn() }))
jest.mock('expo-audio', () => ({ AudioQuality: { MEDIUM: 64 }, IOSOutputFormat: { MPEG4AAC: 'aac ' } }))
jest.mock('expo-file-system', () => ({ File: class {} }))
import { applyChanges } from './remoteSettings'
import { DEFAULT_SETTINGS, sanitize } from './settings'
import { sosMessage } from './sos'
import { talkHint, talkLabel, talkLook, textDirection } from './talk'
import { appLanguage, message, speechLanguage, type MessageKey } from './voice'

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
