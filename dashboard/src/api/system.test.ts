import { describe, expect, it } from 'vitest'
import { fetchSystemStatus, formatUptime } from './system.ts'

const jsonResponse = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

describe('fetchSystemStatus', () => {
  it('returns a degraded status as data, not as an error', async () => {
    const body = {
      status: 'degraded',
      checks: { storage: { ok: false, latency_ms: null, detail: 'down' } },
      resources: { cpu_percent: 1, ram_used_mb: 1, ram_total_mb: 2, gpu: null },
    }
    const result = await fetchSystemStatus(async () => jsonResponse(body))
    expect(result.status).toBe('degraded')
    expect(result.checks.storage?.ok).toBe(false)
  })

  it('throws on an HTTP error', async () => {
    await expect(fetchSystemStatus(async () => jsonResponse({}, 500))).rejects.toThrow('500')
  })
})

describe('formatUptime', () => {
  it.each([
    [5, '5s'],
    [65, '1m 5s'],
    [3725, '1h 2m'],
  ])('%i seconds -> %s', (input, expected) => {
    expect(formatUptime(input)).toBe(expected)
  })
})
