import { describe, expect, it } from 'vitest'
import { cameraErrorMessage, cameraPreflight, classifyCameraError } from './camera.ts'

const domError = (name: string) => new DOMException('x', name)

describe('classifyCameraError', () => {
  it.each([
    ['NotAllowedError', 'denied'],
    ['SecurityError', 'denied'],
    ['NotFoundError', 'no-camera'],
    ['OverconstrainedError', 'no-camera'],
    ['NotReadableError', 'busy'],
    ['TypeError', 'unknown'],
  ])('%s -> %s', (name, kind) => {
    expect(classifyCameraError(domError(name))).toBe(kind)
  })

  it('handles non-errors', () => {
    expect(classifyCameraError('boom')).toBe('unknown')
  })
})

describe('cameraPreflight', () => {
  const devices = { getUserMedia: () => Promise.resolve() } as unknown as MediaDevices

  it('flags an insecure page first', () => {
    expect(cameraPreflight(false, devices)).toBe('insecure')
  })
  it('flags a browser without getUserMedia', () => {
    expect(cameraPreflight(true, undefined)).toBe('unsupported')
  })
  it('passes when secure and supported', () => {
    expect(cameraPreflight(true, devices)).toBeNull()
  })
})

describe('cameraErrorMessage', () => {
  it('never says "safe" (assistant rule) and tells the user what to do', () => {
    for (const kind of ['insecure', 'unsupported', 'denied', 'no-camera', 'busy', 'unknown'] as const) {
      const msg = cameraErrorMessage(kind).toLowerCase()
      expect(msg).not.toMatch(/\bsafe(ly)?\b/)
      expect(msg.length).toBeGreaterThan(10)
    }
    expect(cameraErrorMessage('denied')).toMatch(/Start again/)
  })
})
