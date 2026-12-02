import { sanitize } from './settings'
import {
  appLanguage,
  askByVoice,
  clientTimings,
  describeTimings,
  message,
  questionForm,
  RECORDING_OPTIONS,
  sendTimings,
  speakInOrder,
  speechLanguage,
  startThinking,
  startThinkingTone,
  THINKING_AFTER_MS,
  THINKING_EVERY_MS,
  TONE_SEEK_MAX_MS,
} from './voice'

jest.mock('expo-secure-store', () => ({ getItemAsync: jest.fn(), setItemAsync: jest.fn() }))
jest.mock('expo-audio', () => ({
  AudioQuality: { MEDIUM: 64 },
  IOSOutputFormat: { MPEG4AAC: 'aac ' },
}))
// expo-file-system's File is native; this stand-in has the same Blob-like surface that
// expo/fetch reads: name (the file name), type (MIME) and bytes().
jest.mock(
  'expo-file-system',
  () => ({
    File: class {
      uri: string
      name: string
      type = 'audio/mp4'
      constructor(uri: string) {
        this.uri = uri
        this.name = uri.split('/').pop() ?? ''
      }
      async bytes() {
        return new Uint8Array([0x66, 0x74, 0x79, 0x70]) // "ftyp", as in an .m4a
      }
    },
  }),
  { virtual: true },
)

const URLS = { http: 'https://192.168.40.101:8000', ws: 'wss://192.168.40.101:8000' }

/** Field names and string values of a FormData, whatever the FormData implementation. */
function fields(form: FormData): Record<string, string> {
  const parts = (form as unknown as { _parts?: [string, unknown][] })._parts
  const entries: [string, unknown][] = parts ?? [...(form as unknown as Iterable<[string, unknown]>)]
  // Node's FormData (used by Jest) turns React Native's file object into a string: leave it out.
  return Object.fromEntries(entries.filter(([k, v]) => k !== 'audio' && typeof v === 'string')) as Record<string, string>
}

describe('recording format', () => {
  it('records small mono AAC at 16 kHz in an .m4a file', () => {
    expect(RECORDING_OPTIONS).toMatchObject({ extension: '.m4a', sampleRate: 16000, numberOfChannels: 1, bitRate: 32000 })
  })

  it('reports the microphone level, which ends a question on silence', () => {
    expect(RECORDING_OPTIONS.isMeteringEnabled).toBe(true)
  })
})

describe('languages', () => {
  it('speaks the answer in its own language', () => {
    expect(speechLanguage('fr')).toBe('fr-FR')
    expect(speechLanguage('en')).toBe('en-US')
  })

  it('uses English for the app messages unless French is chosen', () => {
    expect(appLanguage('auto')).toBe('en')
    expect(appLanguage('fr')).toBe('fr')
    expect(message('nothingHeard', 'fr')).toMatch(/rien entendu/)
  })

  it('keeps the question language setting, default Detect', () => {
    expect(sanitize({}).questionLanguage).toBe('auto')
    expect(sanitize({ questionLanguage: 'fr' }).questionLanguage).toBe('fr')
    expect(sanitize({ questionLanguage: 'de' }).questionLanguage).toBe('auto')
  })
})

describe('questionForm', () => {
  it('asks for the ElevenLabs voice only when the app speaks (0.9.1)', () => {
    expect(fields(questionForm({ uri: 'file:///q.m4a', sessionId: null, language: 'en', tts: true }))).toEqual({
      lang: 'en',
      app_lang: 'en',
      tts: '1',
    })
    expect(fields(questionForm({ uri: 'file:///q.m4a', sessionId: null, language: 'en', tts: false })).tts).toBeUndefined()
  })

  it('passes the language to the server only when it is known', () => {
    expect(fields(questionForm({ uri: 'file:///q.m4a', sessionId: 's1', language: 'fr' }))).toEqual({
      session_id: 's1',
      lang: 'fr',
      app_lang: 'fr',
    })
    expect(fields(questionForm({ uri: 'file:///q.m4a', sessionId: null, language: 'auto' }))).toEqual({
      app_lang: 'en',
    })
  })
})

describe('askByVoice', () => {
  it('posts the recording with the token header (never in the URL)', async () => {
    const fetchImpl = jest.fn(async () => new Response(JSON.stringify({ answer_id: 'a1', answer: 'A door.' })))
    const answer = await askByVoice(URLS, 'secret', { uri: 'file:///q.m4a', sessionId: null, language: 'auto' }, fetchImpl)
    expect(answer.answer).toBe('A door.')
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('https://192.168.40.101:8000/api/questions')
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer secret')
  })

  it('reports the server message on an error', async () => {
    const fetchImpl = jest.fn(async () => new Response(JSON.stringify({ detail: 'audio longer than 30 s' }), { status: 422 }))
    await expect(
      askByVoice(URLS, '', { uri: 'file:///q.m4a', sessionId: null, language: 'en' }, fetchImpl),
    ).rejects.toThrow('audio longer than 30 s')
  })
})

describe('timings', () => {
  it('measures from releasing the button to hearing the answer', () => {
    const timings = clientTimings({
      stopPressed: 1000,
      fileReady: 1080,
      requestSent: 1100,
      responseReceived: 3300,
      speechStarted: 3450,
      speechDone: 6000,
    })
    expect(timings).toEqual({
      stop_to_file_ms: 80,
      upload_ms: 2200,
      response_to_speech_ms: 150,
      speech_ms: 2550,
      stop_to_speech_ms: 2450,
    })
    expect(describeTimings(timings)).toBe('answer heard 2.5 s after the question ended (server round trip 2.2 s)')
  })

  it('leaves out what was not measured', () => {
    expect(clientTimings({ stopPressed: 1000, fileReady: 1050 })).toEqual({ stop_to_file_ms: 50 })
  })

  it('sends the timings for that answer', async () => {
    const fetchImpl = jest.fn(async () => new Response(null, { status: 204 }))
    await sendTimings(URLS, 't', 'a1', { upload_ms: 10 }, fetchImpl)
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('https://192.168.40.101:8000/api/questions/a1/timings')
    expect(JSON.parse(String(init.body))).toEqual({ upload_ms: 10 })
  })
})

describe('thinking tone', () => {
  beforeEach(() => jest.useFakeTimers())
  afterEach(() => jest.useRealTimers())

  it('starts 1.5 s after sending, announces once and repeats until stopped', () => {
    const ticks = jest.fn()
    const first = jest.fn()
    const stop = startThinking(ticks, first)
    jest.advanceTimersByTime(1499)
    expect(ticks).not.toHaveBeenCalled()
    jest.advanceTimersByTime(1)
    expect(first).toHaveBeenCalledTimes(1)
    expect(ticks).toHaveBeenCalledTimes(1)
    jest.advanceTimersByTime(2400)
    expect(ticks).toHaveBeenCalledTimes(3)
    stop()
    jest.advanceTimersByTime(5000)
    expect(ticks).toHaveBeenCalledTimes(3)
    expect(first).toHaveBeenCalledTimes(1)
  })

  it('stays silent when the answer comes within 1.5 s', () => {
    const ticks = jest.fn()
    const first = jest.fn()
    const stop = startThinking(ticks, first)
    jest.advanceTimersByTime(1200)
    stop()
    jest.advanceTimersByTime(5000)
    expect(ticks).not.toHaveBeenCalled()
    expect(first).not.toHaveBeenCalled()
  })
})

describe('the request body the phone really sends', () => {
  // On the phone, FormData is React Native's, patched by Expo, and the body is built by
  // expo/fetch's converter. Build it the same way here instead of skipping the audio part.
  /* eslint-disable @typescript-eslint/no-require-imports */
  const RNFormData = require('react-native/Libraries/Network/FormData').default
  // jest-expo mocks the patch (it is for the native runtime only): use the real one.
  const { installFormDataPatch } = jest.requireActual('expo/src/winter/FormData')
  const { convertFormDataAsync } = jest.requireActual('expo/src/winter/fetch/convertFormData')
  /* eslint-enable @typescript-eslint/no-require-imports */
  installFormDataPatch(RNFormData)
  const BOUNDARY = '----ExpoFetchFormBoundary0000000000000000'

  it('carries the recording as a file part that expo/fetch can encode', async () => {
    const form = questionForm({ uri: 'file:///cache/rec-1.m4a', sessionId: 's1', language: 'en' }, RNFormData)
    const { body } = await convertFormDataAsync(form, BOUNDARY)
    const text = new TextDecoder().decode(body)
    // a file part (with a filename) is what the server reads as the uploaded audio
    expect(text).toContain('content-disposition: form-data; name="audio"; filename="rec-1.m4a"\r\n')
    expect(text).toContain('content-type: audio/mp4\r\n\r\nftyp\r\n')
    expect(text).toContain('name="lang"\r\n\r\nen\r\n')
    expect(text).toContain('name="session_id"\r\n\r\ns1\r\n')
  })

  it("would have caught the bug: React Native's {uri, name, type} object is refused", async () => {
    const form = new RNFormData()
    form.append('audio', { uri: 'file:///cache/rec-1.m4a', name: 'question.m4a', type: 'audio/mp4' })
    await expect(convertFormDataAsync(form, BOUNDARY)).rejects.toThrow('Unsupported FormDataPart implementation')
  })
})

describe('speaking the answer', () => {
  /** A player whose rewind can be held, like expo-audio's asynchronous seekTo. */
  function player(log: string[]) {
    let release: () => void = () => undefined
    return {
      hold: false,
      seekTo(this: { hold: boolean }) {
        log.push('seek')
        return this.hold ? new Promise<void>((resolve) => (release = resolve)) : Promise.resolve()
      },
      play: () => log.push('tone plays'),
      pause: () => log.push('tone paused'),
      release: () => release(),
    }
  }

  it('stops the tone, turns recording off, sets the audio mode, then speaks', async () => {
    const log: string[] = []
    await speakInOrder({
      stopTone: async () => {
        await Promise.resolve()
        log.push('tone stopped')
      },
      stopRecording: async () => {
        await Promise.resolve()
        log.push('recording off')
      },
      setAudioMode: async () => {
        await new Promise((resolve) => setTimeout(resolve, 5))
        log.push('audio mode set')
      },
      speak: () => log.push('speak'),
    })
    expect(log).toEqual(['tone stopped', 'recording off', 'audio mode set', 'speak'])
  })

  it('still speaks when an earlier step fails', async () => {
    const speak = jest.fn()
    await speakInOrder({
      stopTone: () => {
        throw new Error('no player')
      },
      stopRecording: async () => Promise.reject(new Error('not recording')),
      setAudioMode: async () => undefined,
      speak,
    })
    expect(speak).toHaveBeenCalledTimes(1)
  })

  it('an answer arriving while a tone tick is rewinding: the tone never starts over the speech', async () => {
    jest.useFakeTimers()
    const log: string[] = []
    const tonePlayer = player(log)
    const tone = startThinkingTone(tonePlayer, () => log.push('announced'))
    jest.advanceTimersByTime(1500) // first tick: plays
    await Promise.resolve()
    await Promise.resolve()
    tonePlayer.hold = true // the next tick's rewind is still under way ...
    jest.advanceTimersByTime(1200)
    expect(log.at(-1)).toBe('seek')
    jest.useRealTimers()

    // ... when the answer arrives
    const speaking = speakInOrder({
      stopTone: () => tone.stop(),
      stopRecording: () => undefined,
      setAudioMode: () => undefined,
      speak: () => log.push('speak'),
    })
    setTimeout(() => tonePlayer.release(), 5) // the rewind finishes a moment later, as on the phone
    await speaking
    expect(log).toEqual(['announced', 'seek', 'tone plays', 'seek', 'tone paused', 'speak'])
    // and nothing plays afterwards
    await new Promise((resolve) => setTimeout(resolve, 10))
    expect(log.at(-1)).toBe('speak')
  })

  // iPhone check of 97e523a (Dec 2): the thinking tone was not heard while waiting.
  it('the thinking tone plays during a question: audio mode set again, then the tone', async () => {
    jest.useFakeTimers()
    const log: string[] = []
    const tone = startThinkingTone(player(log), () => log.push('announced'), globalThis, async () => {
      log.push('playback mode')
    })
    await jest.advanceTimersByTimeAsync(THINKING_AFTER_MS + 10)
    expect(log).toEqual(['announced', 'playback mode', 'seek', 'tone plays'])
    await jest.advanceTimersByTimeAsync(THINKING_EVERY_MS)
    expect(log.filter((l) => l === 'tone plays')).toHaveLength(2) // mode set only once
    expect(log.filter((l) => l === 'playback mode')).toHaveLength(1)
    await tone.stop()
    jest.useRealTimers()
  })

  it('the thinking tone still plays when setting the mode or the rewind never answers', async () => {
    jest.useFakeTimers()
    const log: string[] = []
    const p = player(log)
    p.hold = true // the rewind never reports back
    const tone = startThinkingTone(p, () => undefined, globalThis, () => new Promise<void>(() => undefined))
    await jest.advanceTimersByTimeAsync(THINKING_AFTER_MS + 2 * TONE_SEEK_MAX_MS + 10)
    expect(log).toContain('tone plays')
    void tone.stop()
    jest.useRealTimers()
  })
})
