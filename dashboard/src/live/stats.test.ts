import { describe, expect, it } from 'vitest'
import { computeFps, readInboundVideo } from './stats.ts'

describe('readInboundVideo', () => {
  it('picks the inbound video entry', () => {
    const report = [
      { type: 'transport' },
      { type: 'inbound-rtp', kind: 'audio', framesDecoded: 1 },
      { type: 'inbound-rtp', kind: 'video', timestamp: 1000, framesDecoded: 30, frameWidth: 640, frameHeight: 360, framesPerSecond: 15 },
    ]
    expect(readInboundVideo(report)).toEqual({ timestamp: 1000, framesDecoded: 30, width: 640, height: 360, reportedFps: 15 })
  })

  it('returns null without video', () => {
    expect(readInboundVideo([{ type: 'transport' }])).toBeNull()
  })
})

describe('computeFps', () => {
  const sample = (timestamp: number, framesDecoded: number) => ({ timestamp, framesDecoded, width: 640, height: 360, reportedFps: null })

  it('derives fps from decoded frames when the browser does not report it', () => {
    expect(computeFps(sample(0, 0), sample(2000, 30))).toBe(15)
  })
  it('prefers the reported value', () => {
    expect(computeFps(null, { ...sample(0, 0), reportedFps: 14 })).toBe(14)
  })
  it('needs two samples otherwise', () => {
    expect(computeFps(null, sample(0, 0))).toBeNull()
  })
})
