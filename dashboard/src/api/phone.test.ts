import { describe, expect, it } from 'vitest'
import { addObstacle, applySosEvent, changePhoneSettings, describePhoneSettings, type SosAlert } from './phone.ts'

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

describe('SOS alerts', () => {
  it('a raised alert goes on top until it is seen', () => {
    let active: SosAlert[] = []
    active = applySosEvent(active, { type: 'sos.raised', id: 'a', raised_at: '2026-11-29T18:00:00Z', frame_id: 'f', frame_age_s: 2 })
    active = applySosEvent(active, { type: 'sos.raised', id: 'b', raised_at: '2026-11-29T18:01:00Z', frame_id: null })
    expect(active.map((a) => a.id)).toEqual(['b', 'a'])
    expect(active[1]).toMatchObject({ frame_id: 'f', frame_age_s: 2, seen_at: null })
    active = applySosEvent(active, { type: 'sos.seen', id: 'b' })
    expect(active.map((a) => a.id)).toEqual(['a'])
    expect(applySosEvent(active, { type: 'frame.stored' })).toBe(active)
  })
})

describe('phone settings', () => {
  it('sends only the changes and returns what the phone confirmed', async () => {
    let sent: unknown = null
    const result = await changePhoneSettings({ silenceMs: 3000 }, async (_url, init) => {
      sent = JSON.parse(String(init?.body))
      return json({ connected: true, settings: { silenceMs: 3000 }, reported_at: null })
    })
    expect(sent).toEqual({ changes: { silenceMs: 3000 } })
    expect(result.settings).toEqual({ silenceMs: 3000 })
  })

  it("shows the server's reason when a change is refused", async () => {
    await expect(
      changePhoneSettings({ silenceMs: 3000 }, async () => json({ detail: 'Set API_TOKEN on the server to change the phone settings' }, 403)),
    ).rejects.toThrow('API_TOKEN')
  })

  it('describes the settings in words', () => {
    const rows = Object.fromEntries(describePhoneSettings({ silenceMs: 1500, voiceEnabled: false, speechRate: 1.25, speechVolume: 0.75, questionLanguage: 'auto' }))
    expect(rows).toMatchObject({
      'Silence ends a question after': '1.5 s',
      Voice: 'off (VoiceOver reads the answers)',
      'Speech rate': 'Fast',
      Volume: '75 %',
      Language: 'Detect',
    })
  })
})

describe('addObstacle', () => {
  it('adds obstacle.warning events newest first, at most 10, and ignores other events', () => {
    let list = addObstacle([], { type: 'stream.state' })
    expect(list).toEqual([])
    for (let i = 0; i < 12; i++) {
      list = addObstacle(list, {
        type: 'obstacle.warning',
        at: `t${i}`,
        label: 'car',
        reason: 'close',
        area: 0.2,
        phrases: { en: 'Car ahead.' },
      })
    }
    expect(list).toHaveLength(10)
    expect(list[0]?.at).toBe('t11')
    expect(list[0]?.phrases.en).toBe('Car ahead.')
  })
})

describe('addObstacle (keyframe warnings, 0.13.0)', () => {
  it('keeps the keyframe source and age', () => {
    const [item] = addObstacle([], {
      type: 'obstacle.warning',
      label: 'door',
      reason: 'close',
      area: 0.3,
      phrases: { en: 'Door ahead.' },
      source: 'keyframe',
      age_s: 0.7,
    })
    expect(item?.source).toBe('keyframe')
    expect(item?.age_s).toBe(0.7)
  })
})
