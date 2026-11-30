import { describe, expect, it } from 'vitest'
import { describeAge, describeScore, searchFrames } from './index.ts'

describe('searchFrames', () => {
  it('asks for the top 5 with the trimmed query in the URL', async () => {
    let url = ''
    const fetchImpl = (async (input: string) => {
      url = input
      return new Response(JSON.stringify({ q: 'exit', vector_used: true, items: [] }), { status: 200 })
    }) as unknown as typeof fetch
    const results = await searchFrames('  exit sign ', fetchImpl)
    expect(url).toBe('/api/frames/search?q=exit+sign&limit=5')
    expect(results.items).toEqual([])
  })

  it('throws on a server error', async () => {
    const fetchImpl = (async () => new Response('', { status: 503 })) as unknown as typeof fetch
    await expect(searchFrames('exit', fetchImpl)).rejects.toThrow('503')
  })
})

describe('describe helpers', () => {
  it('explain the score and the age', () => {
    expect(describeScore({ text: 0.92, vector: 0.4, recency: 0.81, total: 0.6, cosine: 0.3 })).toBe(
      'text 0.92 · meaning 0.40 · recent 0.81',
    )
    expect(describeAge(45)).toBe('45 s ago')
    expect(describeAge(190)).toBe('3 min ago')
  })
})
