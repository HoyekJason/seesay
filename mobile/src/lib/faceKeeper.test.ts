// Keeper exception (0.10.0): the phone reads it and switches it; the server decides.
import { faceKeeperSummary, setFaceKeeperException } from './faceKeeper'

const urls = { http: 'https://10.0.0.5:8000', ws: 'wss://10.0.0.5:8000' }
const base = { enrolled: true, name: 'Jason', exception_enabled: false, available: true }

describe('faceKeeperSummary', () => {
  it('says who stays unblurred only when the exception is on', () => {
    expect(faceKeeperSummary({ ...base, exception_enabled: true })).toMatch(/^On: Jason's face stays unblurred/)
    expect(faceKeeperSummary(base)).toBe('Off: everyone is blurred, Jason too.')
  })

  it('says everyone is blurred without a keeper or without the face models', () => {
    expect(faceKeeperSummary({ ...base, enrolled: false, name: null })).toMatch(/Everyone is blurred/)
    expect(faceKeeperSummary({ ...base, available: false })).toMatch(/everyone is blurred/)
    expect(faceKeeperSummary(null)).toMatch(/Not loaded/)
  })
})

describe('setFaceKeeperException', () => {
  afterEach(() => jest.restoreAllMocks())

  it('sends the switch with the token in a header, never in the URL', async () => {
    const fetchMock = jest
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(new Response(JSON.stringify({ ...base, exception_enabled: true }), { status: 200 }))
    const state = await setFaceKeeperException(urls, 'secret', true)
    expect(state.exception_enabled).toBe(true)
    const [url, init] = fetchMock.mock.calls[0]!
    expect(url).toBe('https://10.0.0.5:8000/api/keeper/exception')
    expect(String(url)).not.toContain('secret')
    expect((init as RequestInit).headers).toMatchObject({ Authorization: 'Bearer secret' })
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({ enabled: true })
  })

  it('explains a refusal when nobody is enrolled', async () => {
    jest.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('{}', { status: 409 }))
    await expect(setFaceKeeperException(urls, '', true)).rejects.toThrow('No keeper is enrolled')
  })
})
