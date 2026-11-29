// SOS from the phone (0.9.2): countdown, sending, the call offer.
import { cleanPhoneNumber, sendSos, sosMessage, startCountdown, telUrl } from './sos'

const urls = { http: 'https://10.0.0.5:8000', ws: 'wss://10.0.0.5:8000' }

describe('SOS countdown', () => {
  beforeEach(() => jest.useFakeTimers())
  afterEach(() => jest.useRealTimers())

  it('says 3, 2, 1 one second apart, then fires', () => {
    const events: string[] = []
    startCountdown((n) => events.push(String(n)), () => events.push('fire'))
    expect(events).toEqual(['3'])
    jest.advanceTimersByTime(1000)
    expect(events).toEqual(['3', '2'])
    jest.advanceTimersByTime(2000)
    expect(events).toEqual(['3', '2', '1', 'fire'])
  })

  it('a tap during the countdown cancels it: nothing is sent', () => {
    const events: string[] = []
    const countdown = startCountdown((n) => events.push(String(n)), () => events.push('fire'))
    jest.advanceTimersByTime(1500)
    countdown.cancel()
    jest.advanceTimersByTime(10_000)
    expect(events).toEqual(['3', '2'])
  })
})

describe('sending the SOS', () => {
  it('posts the session with the token header, never in the URL', async () => {
    const fetchImpl = jest.fn(async () => Response.json({ raised_at: '2026-11-29T18:00:00Z' }, { status: 201 }))
    const result = await sendSos(urls, 'tok', 's1', fetchImpl as unknown as typeof fetch)
    expect(result).toEqual({ sent: true, at: '2026-11-29T18:00:00Z' })
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('https://10.0.0.5:8000/api/sos')
    expect(url).not.toContain('tok')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer tok')
    expect(JSON.parse(String(init.body))).toEqual({ session_id: 's1' })
  })

  it('an unknown session (server restarted) is sent again without it', async () => {
    const fetchImpl = jest
      .fn()
      .mockResolvedValueOnce(new Response('', { status: 404 }))
      .mockResolvedValueOnce(Response.json({ raised_at: 'x' }, { status: 201 }))
    const result = await sendSos(urls, '', 's-old', fetchImpl as unknown as typeof fetch)
    expect(result.sent).toBe(true)
    expect(JSON.parse(String((fetchImpl.mock.calls[1] as [string, RequestInit])[1].body))).toEqual({})
  })

  it('never throws: no address, a refused token or no network still lead to the call offer', async () => {
    expect(await sendSos(null, '', null)).toEqual({ sent: false, reason: 'no server address' })
    const refused = jest.fn(async () => new Response('', { status: 401 }))
    expect(await sendSos(urls, 'bad', null, refused as unknown as typeof fetch)).toEqual({
      sent: false,
      reason: 'server answered 401',
    })
    const down = jest.fn(async () => {
      throw new TypeError('Network request failed')
    })
    expect((await sendSos(urls, '', null, down as unknown as typeof fetch)).sent).toBe(false)
  })
})

describe('the keeper number', () => {
  it('keeps digits and one leading +, and builds a tel: link', () => {
    expect(cleanPhoneNumber('+961 70 123-456')).toBe('+96170123456')
    expect(cleanPhoneNumber('(03) 12 34 56')).toBe('03123456')
    expect(cleanPhoneNumber('12')).toBe('')
    expect(cleanPhoneNumber(7)).toBe('')
    expect(telUrl('+961 70 123 456')).toBe('tel:+96170123456')
    expect(telUrl('')).toBeNull()
  })

  it('says what happened and what to do next, in the app language', () => {
    expect(sosMessage({ sent: true, at: 'x' }, 'Maya', true, 'en')).toBe('SOS alert sent. Tap Call to call Maya.')
    expect(sosMessage({ sent: false, reason: 'x' }, '', true, 'en')).toBe(
      'The SOS alert could not be sent. Tap Call to call your contact.',
    )
    expect(sosMessage({ sent: true, at: 'x' }, '', false, 'fr')).toBe(
      "Alerte SOS envoyée. Aucun numéro d'urgence dans les réglages.",
    )
  })
})
