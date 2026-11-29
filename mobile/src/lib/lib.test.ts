import { backoffDelay, base64ByteLength, HEADER_BYTES, packFrame, parseServerMessage } from './protocol'
import { StillPublisher, type PublisherState, type PublisherStats } from './publisher'
import { authHeaders, parseServerAddress } from './server'
import { sanitize, sanitizeSizes } from './settings'

jest.mock('expo-secure-store', () => ({ getItemAsync: jest.fn(), setItemAsync: jest.fn() }))

describe('parseServerAddress', () => {
  it('accepts a LAN IP, a hotspot IP with port, and full URLs', () => {
    expect(parseServerAddress('192.168.40.101')).toEqual({ http: 'http://192.168.40.101:8000', ws: 'ws://192.168.40.101:8000' })
    expect(parseServerAddress(' 172.20.10.2:8000 ')).toEqual({ http: 'http://172.20.10.2:8000', ws: 'ws://172.20.10.2:8000' })
    expect(parseServerAddress('https://192.168.40.101:8000/')).toEqual({
      http: 'https://192.168.40.101:8000',
      ws: 'wss://192.168.40.101:8000',
    })
    expect(parseServerAddress('https://abc-def.trycloudflare.com')).toEqual({
      http: 'https://abc-def.trycloudflare.com',
      ws: 'wss://abc-def.trycloudflare.com',
    })
    expect(parseServerAddress('wss://host.example:8443')).toEqual({ http: 'https://host.example:8443', ws: 'wss://host.example:8443' })
  })

  it('rejects empty input, paths, credentials and nonsense', () => {
    for (const bad of ['', '   ', 'http://', 'two words', 'https://host/path', 'ftp://host', 'user:pw@host:8000', 'host:port']) {
      expect(parseServerAddress(bad)).toBeNull()
    }
  })

  it('sends the token as a header only when there is one', () => {
    expect(authHeaders('')).toEqual({})
    expect(authHeaders('  abc  ')).toEqual({ Authorization: 'Bearer abc' })
  })
})

describe('protocol', () => {
  const bytes = (buffer: ArrayBuffer) => Array.from(new Uint8Array(buffer))

  it('packs the capture time (big-endian, 64 bit) followed by the decoded JPEG bytes', () => {
    const capturedAt = 1_794_480_000_123 // needs more than 32 bits
    const frame = packFrame('/9j/4AAQ', capturedAt) // ff d8 ff e0 00 10
    expect(frame.byteLength).toBe(HEADER_BYTES + 6)
    const view = new DataView(frame)
    expect(view.getUint32(0) * 0x100000000 + view.getUint32(4)).toBe(capturedAt)
    expect(bytes(frame).slice(HEADER_BYTES)).toEqual([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10])
  })

  it('handles base64 padding', () => {
    expect(base64ByteLength('')).toBe(0)
    expect(base64ByteLength('QQ==')).toBe(1)
    expect(base64ByteLength('QUI=')).toBe(2)
    expect(base64ByteLength('QUJD')).toBe(3)
    expect(bytes(packFrame('QQ==', 0)).slice(HEADER_BYTES)).toEqual([65])
    expect(bytes(packFrame('QUI=', 0)).slice(HEADER_BYTES)).toEqual([65, 66])
    expect(() => packFrame('abc', 0)).toThrow()
  })

  it('matches the platform decoder on random data', () => {
    const raw = Uint8Array.from({ length: 1000 }, (_, i) => (i * 37 + 11) % 256)
    const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
    let encoded = ''
    for (let i = 0; i < raw.length; i += 3) {
      const [a, b, c] = [raw[i]!, raw[i + 1], raw[i + 2]]
      const triple = (a << 16) | ((b ?? 0) << 8) | (c ?? 0)
      encoded += alphabet[(triple >> 18) & 63]! + alphabet[(triple >> 12) & 63]!
      encoded += b === undefined ? '=' : alphabet[(triple >> 6) & 63]!
      encoded += c === undefined ? '=' : alphabet[triple & 63]!
    }
    const frame = packFrame(encoded, 5)
    expect(bytes(frame).slice(HEADER_BYTES)).toEqual(Array.from(raw))
  })

  it('parses server messages and ignores anything else', () => {
    expect(parseServerMessage('{"type":"ack","seq":1,"bytes":10,"width":4,"height":2}')).toMatchObject({ type: 'ack', seq: 1 })
    expect(parseServerMessage('{"type":"error","seq":2,"reason":"too_large"}')).toMatchObject({ reason: 'too_large' })
    expect(parseServerMessage('{"type":"other"}')).toBeNull()
    expect(parseServerMessage('not json')).toBeNull()
    expect(parseServerMessage(new ArrayBuffer(2))).toBeNull()
  })

  it('backs off 1, 2, 4, 8 then 10 seconds', () => {
    expect([0, 1, 2, 3, 4, 9].map(backoffDelay)).toEqual([1000, 2000, 4000, 8000, 10000, 10000])
  })
})

describe('settings', () => {
  it('fills defaults and clamps the quality', () => {
    expect(sanitize(null)).toMatchObject({ serverAddress: '', token: '', pictureSize: '1280x720', quality: 0.5 })
    expect(sanitize({ quality: 7 }).quality).toBe(1)
    expect(sanitize({ quality: 0 }).quality).toBe(0.1)
    expect(sanitize({ serverAddress: 'x', skipProcessing: true })).toMatchObject({ serverAddress: 'x', skipProcessing: true })
  })

  it('keeps the camera size names it is given, without junk or duplicates', () => {
    expect(sanitizeSizes(['Photo', '1920x1080', 'Photo', '', 7, null])).toEqual(['Photo', '1920x1080'])
    expect(sanitizeSizes('1920x1080')).toEqual([])
  })
})

// ---------------------------------------------------------------- StillPublisher with fakes

class FakeSocket {
  static instances: FakeSocket[] = []
  readyState = 0
  bufferedAmount = 0
  binaryType = ''
  sent: (string | ArrayBuffer)[] = []
  onopen: (() => void) | null = null
  onmessage: ((event: { data: unknown }) => void) | null = null
  onerror: (() => void) | null = null
  onclose: ((event: { code: number }) => void) | null = null
  constructor(
    readonly url: string,
    readonly headers: Record<string, string>,
  ) {
    FakeSocket.instances.push(this)
  }
  send(data: string | ArrayBuffer) {
    this.sent.push(data)
  }
  close() {
    this.readyState = 3
  }
  open() {
    this.readyState = 1
    this.onopen?.()
  }
  ack(seq: number, bytes = 6) {
    this.onmessage?.({ data: JSON.stringify({ type: 'ack', seq, bytes, width: 1280, height: 720 }) })
  }
  drop(code = 1006) {
    this.readyState = 3
    this.onclose?.({ code })
  }
  get frames() {
    return this.sent.filter((item) => typeof item !== 'string')
  }
}

const flush = async () => {
  for (let i = 0; i < 8; i++) await Promise.resolve()
}

function setup(overrides: { fetchStatus?: number; settings?: boolean } = {}) {
  FakeSocket.instances = []
  const states: PublisherState[] = []
  const stats: PublisherStats[] = []
  let pictures = 0
  const settingsChanges: { id: string; changes: Record<string, unknown> }[] = []
  const fetchImpl = jest.fn(async () =>
    overrides.fetchStatus && overrides.fetchStatus !== 201
      ? new Response('', { status: overrides.fetchStatus })
      : Response.json({ id: 'session-1' }, { status: 201 }),
  )
  const publisher = new StillPublisher({
    urls: { http: 'http://10.0.0.5:8000', ws: 'ws://10.0.0.5:8000' },
    token: 'tok',
    takePicture: async () => {
      pictures += 1
      return { base64: '/9j/4AAQ', width: 1280, height: 720 }
    },
    onState: (state) => states.push(state),
    onStats: (value) => stats.push(value),
    ...(overrides.settings
      ? {
          getSettingsReport: () => ({ silenceMs: 1500 }),
          onSettingsChange: (id: string, changes: Record<string, unknown>) => settingsChanges.push({ id, changes }),
        }
      : {}),
    createSocket: (url, headers) => new FakeSocket(url, headers) as unknown as WebSocket,
    fetchImpl: fetchImpl as unknown as typeof fetch,
  })
  return { publisher, states, stats, fetchImpl, settingsChanges, pictureCount: () => pictures }
}

describe('StillPublisher', () => {
  beforeEach(() => jest.useFakeTimers())
  afterEach(() => jest.useRealTimers())

  it('creates a session with the token header, then connects without the token in the URL', async () => {
    const { publisher, states, fetchImpl } = setup()
    await publisher.start()
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('http://10.0.0.5:8000/api/sessions')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer tok')
    const socket = FakeSocket.instances[0]!
    expect(socket.url).toBe('ws://10.0.0.5:8000/ws/publish?session_id=session-1')
    expect(socket.url).not.toContain('tok')
    expect(socket.headers).toEqual({ Authorization: 'Bearer tok' })
    expect(states.map((s) => s.kind)).toEqual(['starting', 'connecting'])
    publisher.stop()
  })

  it('reports its settings on connect and passes the dashboard changes on (0.9.0)', async () => {
    const { publisher, settingsChanges } = setup({ settings: true })
    await publisher.start()
    const socket = FakeSocket.instances[0]!
    socket.open()
    await flush()
    const texts = socket.sent.filter((item): item is string => typeof item === 'string').map((t) => JSON.parse(t))
    expect(texts.map((t) => t.type)).toEqual(['hello', 'settings'])
    expect(texts[1].settings).toEqual({ silenceMs: 1500 })
    socket.onmessage?.({ data: JSON.stringify({ type: 'settings.set', id: 'r1', changes: { silenceMs: 3000 } }) })
    expect(settingsChanges).toEqual([{ id: 'r1', changes: { silenceMs: 3000 } }])
    expect(publisher.sendJson({ type: 'settings.applied', id: 'r1', settings: { silenceMs: 3000 } })).toBe(true)
    expect(JSON.parse(socket.sent.at(-1) as string).type).toBe('settings.applied')
    publisher.stop()
    expect(publisher.sendJson({ type: 'x' })).toBe(false) // no connection: nothing sent
  })

  it('sends one picture at a time: the next only after the ack', async () => {
    const { publisher, stats, pictureCount } = setup()
    await publisher.start()
    const socket = FakeSocket.instances[0]!
    socket.open()
    await flush()
    expect(JSON.parse(socket.sent[0] as string).type).toBe('hello')
    expect(socket.frames).toHaveLength(1)
    await flush()
    expect(socket.frames).toHaveLength(1) // still waiting for the ack
    expect(pictureCount()).toBe(1)

    socket.ack(1)
    await flush()
    expect(socket.frames).toHaveLength(2)
    expect(stats.at(-1)).toMatchObject({ acked: 1, width: 1280, height: 720, bufferedAmountSupported: true })
    publisher.stop()
  })

  it('skips taking a picture while the socket still has bytes buffered', async () => {
    const { publisher, pictureCount } = setup()
    await publisher.start()
    const socket = FakeSocket.instances[0]!
    socket.bufferedAmount = 5000
    socket.open()
    await flush()
    expect(pictureCount()).toBe(0)
    socket.bufferedAmount = 0
    await jest.advanceTimersByTimeAsync(150)
    await flush()
    expect(pictureCount()).toBe(1)
    publisher.stop()
  })

  it('reconnects with backoff to the same session', async () => {
    const { publisher, states, fetchImpl } = setup()
    await publisher.start()
    FakeSocket.instances[0]!.open()
    await flush()
    FakeSocket.instances[0]!.drop()
    expect(states.at(-1)).toMatchObject({ kind: 'reconnecting', attempt: 1, delayMs: 1000 })
    await jest.advanceTimersByTimeAsync(1000)
    expect(FakeSocket.instances).toHaveLength(2)
    expect(FakeSocket.instances[1]!.url).toContain('session_id=session-1') // same session
    expect(fetchImpl).toHaveBeenCalledTimes(1) // no new session

    FakeSocket.instances[1]!.drop() // never opened
    expect(states.at(-1)).toMatchObject({ kind: 'reconnecting', attempt: 2, delayMs: 2000 })
    publisher.stop()
    await jest.advanceTimersByTimeAsync(5000)
    expect(FakeSocket.instances).toHaveLength(2) // stopped: no further attempts
  })

  it('stops with a clear reason when the session or the token is refused', async () => {
    for (const [code, text] of [
      [4404, 'session'],
      [4401, 'token'],
      [4409, 'Another device'],
    ] as const) {
      const { publisher, states } = setup()
      await publisher.start()
      FakeSocket.instances[0]!.open()
      await flush()
      FakeSocket.instances[0]!.drop(code)
      const last = states.at(-1)
      expect(last?.kind).toBe('stopped')
      expect(last?.kind === 'stopped' ? last.reason : '').toContain(text)
    }
  })

  it('reports an unreachable server or a refused token at Start', async () => {
    const refused = setup({ fetchStatus: 401 })
    await refused.publisher.start()
    const last = refused.states.at(-1)
    expect(last?.kind === 'stopped' ? last.reason : '').toContain('access token')
    expect(FakeSocket.instances).toHaveLength(0)
  })
})
