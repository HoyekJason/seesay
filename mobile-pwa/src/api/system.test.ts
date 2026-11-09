import { describe, expect, it } from 'vitest'
import { fetchSystemConfig } from './system.ts'

const jsonResponse = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

describe('fetchSystemConfig', () => {
  it('returns the config when the server answers', async () => {
    const config = { strategy: 'hybrid', server_sample_fps: 2, frame_retention_minutes: 30, thresholds: {} }
    const result = await fetchSystemConfig(async () => jsonResponse(config))
    expect(result.strategy).toBe('hybrid')
  })

  it('throws on an HTTP error', async () => {
    await expect(fetchSystemConfig(async () => jsonResponse({}, 502))).rejects.toThrow('502')
  })

  it('rejects an unknown strategy', async () => {
    const bad = { strategy: 'cloud', thresholds: {} }
    await expect(fetchSystemConfig(async () => jsonResponse(bad))).rejects.toThrow('Unexpected')
  })
})
