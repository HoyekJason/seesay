import { expect, it } from 'vitest'
import { checkAuth, login } from './auth.ts'

it('reads whether a token is required and whether this browser is authorized', async () => {
  const fetchImpl = (async () => Response.json({ required: true, authorized: false })) as typeof fetch
  expect(await checkAuth(fetchImpl)).toEqual({ required: true, authorized: false })
})

it('sends the token in the request body, never in the URL', async () => {
  let url = ''
  let body = ''
  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
    url = String(input)
    body = String(init?.body)
    return new Response(null, { status: 204 })
  }) as typeof fetch
  expect(await login('abc', fetchImpl)).toBe(true)
  expect(url).toBe('/api/auth/login')
  expect(JSON.parse(body)).toEqual({ token: 'abc' })
})

it('reports a wrong token as false and other failures as errors', async () => {
  const wrong = (async () => new Response('', { status: 401 })) as typeof fetch
  expect(await login('x', wrong)).toBe(false)
  const broken = (async () => new Response('', { status: 500 })) as typeof fetch
  await expect(login('x', broken)).rejects.toThrow('500')
})
