import { describe, expect, it } from 'vitest'
import { enrolKeeper, keeperError } from './keeper.ts'

describe('keeperError', () => {
  it('uses a readable message for each server code, with the photo number', () => {
    expect(keeperError(422, { detail: { code: 'no_single_face', message: 'x', photo: 2 } })).toBe(
      'Each photo needs exactly one clear, large face. (photo 2)',
    )
    expect(keeperError(422, { detail: { code: 'consent_required', message: 'x' } })).toBe('Tick the consent box first.')
  })

  it('falls back to the server message, then to the status', () => {
    expect(keeperError(500, { detail: { code: 'other', message: 'boom' } })).toBe('boom')
    expect(keeperError(502, null)).toBe('Server answered 502')
  })
})

describe('enrolKeeper', () => {
  it('sends name, consent and every photo as multipart', async () => {
    let sent: FormData | null = null
    const fetchImpl = (async (_url: string, init: RequestInit) => {
      sent = init.body as FormData
      return new Response(JSON.stringify({ enrolled: true }), { status: 201 })
    }) as unknown as typeof fetch
    const photo = new File(['x'], 'a.jpg', { type: 'image/jpeg' })
    await enrolKeeper('Jason', true, [photo, photo, photo], fetchImpl)
    const form = sent as unknown as FormData
    expect(form.get('name')).toBe('Jason')
    expect(form.get('consent')).toBe('true')
    expect(form.getAll('photos')).toHaveLength(3)
  })

  it('throws the readable message on a refusal', async () => {
    const fetchImpl = (async () =>
      new Response(JSON.stringify({ detail: { code: 'keeper_exists', message: 'x' } }), {
        status: 409,
      })) as unknown as typeof fetch
    await expect(enrolKeeper('J', true, [], fetchImpl)).rejects.toThrow('A keeper is already enrolled')
  })
})
